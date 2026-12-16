"""Debounced live workspace watcher supporting watchfiles and zero-dep poll fallback."""

import importlib
import os
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from magallan.adapters.filesystem.preflight_scanner import take_fast_watch_snapshot
from magallan.adapters.filesystem.workspace_scanner import (
    IGNORE_FILENAMES,
    MAX_IGNORE_FILE_BYTES,
)
from magallan.config import MagallanSettings, StorageError, load_settings
from magallan.domain.indexing import (
    FileChangeKind,
    IgnoreRule,
    RawFileEvent,
    coalesce_file_events,
    is_transient_editor_temp_path,
    is_watch_control_path,
    parse_ignore_lines,
    should_watch_relative_path,
)

DEFAULT_POLL_INTERVAL_MS = 40
_EVENT_KIND_MAP = {
    1: FileChangeKind.ADDED,
    2: FileChangeKind.MODIFIED,
    3: FileChangeKind.DELETED,
}


def _load_ignore_rules_for_path(
    resolved_root: Path,
    rel_posix_path: str,
) -> tuple[tuple[IgnoreRule, ...], frozenset[str]]:
    parts = [part for part in rel_posix_path.split("/") if part]
    rules: list[IgnoreRule] = []
    cur_dir = resolved_root
    cur_rel = ""
    for depth in range(len(parts)):
        for name in IGNORE_FILENAMES:
            ignore_file = cur_dir / name
            try:
                if (
                    ignore_file.is_file()
                    and not ignore_file.is_symlink()
                    and ignore_file.stat().st_size <= MAX_IGNORE_FILE_BYTES
                ):
                    raw_text = ignore_file.read_text(encoding="utf-8", errors="replace")
                    rules.extend(parse_ignore_lines(raw_text, scope_dir=cur_rel))
            except OSError:
                continue
        if depth + 1 < len(parts):
            cur_rel = f"{cur_rel}/{parts[depth]}" if cur_rel else parts[depth]
            cur_dir = cur_dir / parts[depth]
    siblings: set[str] = set()
    try:
        with os.scandir(cur_dir) as dir_iter:
            siblings = {entry.name.lower() for entry in dir_iter}
    except OSError:
        siblings = set()
    return tuple(rules), frozenset(siblings)


def filter_watchable_paths(
    workspace_root: Path | str,
    raw_paths: Sequence[str | Path],
) -> tuple[str, ...]:
    """Filter raw paths through 7.1a ignore rules, secrets, and workspace boundaries."""
    resolved_root = Path(workspace_root).resolve()
    kept: set[str] = set()
    for raw in raw_paths:
        candidate = Path(raw)
        abs_path = candidate if candidate.is_absolute() else (resolved_root / candidate)
        try:
            resolved_item = abs_path.resolve(strict=False)
            rel_posix = resolved_item.relative_to(resolved_root).as_posix()
        except ValueError:
            continue
        rules, siblings = _load_ignore_rules_for_path(resolved_root, rel_posix)
        if should_watch_relative_path(rel_posix, rules=rules, sibling_names=siblings):
            kept.add(rel_posix)
    return tuple(sorted(kept))


def _diff_snapshots(
    previous: dict[str, tuple[int, int]],
    current: dict[str, tuple[int, int]],
) -> list[RawFileEvent]:
    events: list[RawFileEvent] = []
    for path_key, meta in current.items():
        if path_key not in previous:
            events.append(RawFileEvent(relative_path=path_key, kind=FileChangeKind.ADDED))
        elif previous[path_key] != meta:
            events.append(RawFileEvent(relative_path=path_key, kind=FileChangeKind.MODIFIED))
    for path_key in previous:
        if path_key not in current:
            events.append(RawFileEvent(relative_path=path_key, kind=FileChangeKind.DELETED))
    return events


@dataclass
class _DebounceBuffer:
    pending: list[RawFileEvent] = field(default_factory=list)
    last_event_at: float = 0.0

    def add(self, new_events: Sequence[RawFileEvent], now_mono: float) -> None:
        if new_events:
            self.pending.extend(new_events)
            self.last_event_at = now_mono

    def ready(self, now_mono: float, debounce_seconds: float) -> bool:
        return bool(self.pending) and (now_mono - self.last_event_at) >= debounce_seconds

    def pop_coalesced(self) -> tuple[str, ...]:
        batch = coalesce_file_events(self.pending)
        self.pending.clear()
        return batch


class DebouncedWorkspaceWatcher:
    """Watch workspace edits with debounce + coalescing via watchfiles or scan polling."""

    def __init__(
        self,
        workspace_root: Path | str,
        *,
        settings: MagallanSettings | None = None,
        poll_interval_ms: int = DEFAULT_POLL_INTERVAL_MS,
        prefer_watchfiles: bool = True,
    ) -> None:
        self._root = Path(workspace_root)
        self._settings = settings or load_settings()
        self._poll_interval_ms = max(10, poll_interval_ms)
        self._prefer_watchfiles = prefer_watchfiles

    def watch(
        self,
        on_batch: Callable[[Sequence[str]], None],
        *,
        stop_requested: Callable[[], bool] | None = None,
        debounce_ms: int | None = None,
    ) -> int:
        """Watch workspace changes until stop_requested() returns True; return batch count."""
        if not self._root.exists() or not self._root.is_dir():
            raise StorageError(f"Workspace root directory does not exist: {self._root}")
        effective_debounce = self._settings.debounce_ms if debounce_ms is None else debounce_ms
        if self._prefer_watchfiles:
            wf_module = _try_import_watchfiles()
            if wf_module is not None:
                return self._watch_with_watchfiles(
                    wf_module, on_batch, stop_requested, effective_debounce
                )
        return self._watch_with_polling(on_batch, stop_requested, effective_debounce)

    def _watch_with_watchfiles(
        self,
        wf_module: Any,
        on_batch: Callable[[Sequence[str]], None],
        stop_requested: Callable[[], bool] | None,
        debounce_ms: int,
    ) -> int:
        resolved_root = self._root.resolve()
        stop_event = threading.Event()
        batches_delivered = 0
        if stop_requested is not None and stop_requested():
            return 0

        def _monitor_stop() -> None:
            while not stop_event.is_set():
                if stop_requested is not None and stop_requested():
                    stop_event.set()
                    return
                time.sleep(self._poll_interval_ms / 1000.0)

        if stop_requested is not None:
            threading.Thread(target=_monitor_stop, daemon=True).start()

        watch_fn = wf_module.watch
        try:
            for raw_changes in watch_fn(
                resolved_root,
                debounce=debounce_ms,
                stop_event=stop_event,
            ):
                events = _convert_watchfiles_changes(resolved_root, raw_changes)
                raw_rels = [
                    ev.relative_path
                    for ev in events
                    if not is_transient_editor_temp_path(ev.relative_path)
                ]
                ctrl = [p for p in raw_rels if is_watch_control_path(p)]
                watchable = list(filter_watchable_paths(resolved_root, raw_rels))
                dir_rels = [
                    p
                    for p in raw_rels
                    if p not in watchable and p not in ctrl and (resolved_root / p).is_dir()
                ]
                combined = tuple(dict.fromkeys([*ctrl, *dir_rels, *watchable]))
                if combined:
                    on_batch(combined)
                    batches_delivered += 1
        finally:
            stop_event.set()
        return batches_delivered

    def _watch_with_polling(
        self,
        on_batch: Callable[[Sequence[str]], None],
        stop_requested: Callable[[], bool] | None,
        debounce_ms: int,
    ) -> int:
        snapshot = take_fast_watch_snapshot(self._root, self._settings.max_file_bytes)
        buffer = _DebounceBuffer()
        batches_delivered = 0
        debounce_sec = max(0.01, debounce_ms / 1000.0)
        sleep_sec = self._poll_interval_ms / 1000.0
        while not (stop_requested is not None and stop_requested()):
            if not self._root.exists() or not self._root.is_dir():
                break
            current = take_fast_watch_snapshot(self._root, self._settings.max_file_bytes)
            events = _diff_snapshots(snapshot, current)
            now_mono = time.monotonic()
            if events:
                snapshot = current
                buffer.add(events, now_mono)
            elif buffer.ready(now_mono, debounce_sec):
                batch = buffer.pop_coalesced()
                if batch:
                    on_batch(batch)
                    batches_delivered += 1
            time.sleep(sleep_sec)
        if buffer.pending:
            final_batch = buffer.pop_coalesced()
            if final_batch:
                on_batch(final_batch)
                batches_delivered += 1
        return batches_delivered


def _try_import_watchfiles() -> object | None:
    try:
        return importlib.import_module("watchfiles")
    except ImportError:
        return None


def _convert_watchfiles_changes(
    resolved_root: Path,
    raw_changes: Sequence[tuple[int, str]],
) -> list[RawFileEvent]:
    events: list[RawFileEvent] = []
    for change_code, raw_path in raw_changes:
        try:
            rel_posix = Path(raw_path).resolve(strict=False).relative_to(resolved_root).as_posix()
        except ValueError:
            continue
        events.append(
            RawFileEvent(
                relative_path=rel_posix,
                kind=_EVENT_KIND_MAP.get(int(change_code), FileChangeKind.MODIFIED),
            )
        )
    return events
