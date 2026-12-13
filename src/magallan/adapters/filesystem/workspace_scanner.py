"""Iterative os.scandir workspace scanner enforcing ignore rules and safety jails."""

import os
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from magallan.config import MagallanSettings, StorageError, load_settings
from magallan.domain.contracts import canonical_repo_path
from magallan.domain.indexing import (
    IgnoreRule,
    ScannedFileCandidate,
    WorkspaceScanResult,
    WorkspaceScanStats,
    classify_file_redundancy,
    has_project_manifest_name,
    parse_ignore_lines,
    should_prune_directory,
)
from magallan.domain.parsing import detect_language
from magallan.domain.parsing.disambiguation import AMBIGUOUS_SHARED_EXTENSIONS

HEAD_SAMPLE_BYTES = 2048
MAX_IGNORE_FILE_BYTES = 262_144
AMBIGUOUS_EXTS_WITH_HEADER = frozenset({*AMBIGUOUS_SHARED_EXTENSIONS, ".h"})
IGNORE_FILENAMES = (".gitignore", ".magallanignore")


@dataclass
class _ScanCounters:
    scanned_dirs: int = 0
    pruned_dirs: int = 0
    kept_files: int = 0
    skipped_ignored: int = 0
    skipped_secret: int = 0
    skipped_unsupported: int = 0
    skipped_binary: int = 0
    skipped_too_large: int = 0
    skipped_symlink: int = 0
    skipped_unreadable: int = 0

    def to_contract(self) -> WorkspaceScanStats:
        return WorkspaceScanStats(
            scanned_dirs=self.scanned_dirs,
            pruned_dirs=self.pruned_dirs,
            kept_files=self.kept_files,
            skipped_ignored=self.skipped_ignored,
            skipped_secret=self.skipped_secret,
            skipped_unsupported=self.skipped_unsupported,
            skipped_binary=self.skipped_binary,
            skipped_too_large=self.skipped_too_large,
            skipped_symlink=self.skipped_symlink,
            skipped_unreadable=self.skipped_unreadable,
        )


@dataclass
class _ScanContext:
    resolved_root: Path
    stack: list[tuple[Path, str, tuple[IgnoreRule, ...]]] = field(default_factory=list)
    candidates: list[ScannedFileCandidate] = field(default_factory=list)
    seen_canonical: set[str] = field(default_factory=set)
    counters: _ScanCounters = field(default_factory=_ScanCounters)


@dataclass
class _DirScope:
    rel_dir: str
    scoped_rules: tuple[IgnoreRule, ...]
    has_manifest: bool
    child_dirs: list[tuple[Path, str, tuple[IgnoreRule, ...]]] = field(default_factory=list)


def _read_dir_ignore_rules(abs_dir: Path, rel_dir: str) -> tuple[IgnoreRule, ...]:
    collected: list[IgnoreRule] = []
    for name in IGNORE_FILENAMES:
        ignore_path = abs_dir / name
        try:
            if not ignore_path.is_file() or ignore_path.is_symlink():
                continue
            if ignore_path.stat().st_size > MAX_IGNORE_FILE_BYTES:
                continue
            raw_text = ignore_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        collected.extend(parse_ignore_lines(raw_text, scope_dir=rel_dir))
    return tuple(collected)


def _read_head_bytes(file_path: str) -> bytes | None:
    try:
        with open(file_path, "rb") as handle:
            return handle.read(HEAD_SAMPLE_BYTES)
    except OSError:
        return None


def _is_inside_workspace(entry_path: str, resolved_root: Path) -> bool:
    try:
        return Path(entry_path).resolve(strict=True).is_relative_to(resolved_root)
    except OSError:
        return False


def _record_skip_reason(reason: str, counters: _ScanCounters) -> None:
    if reason == "secret":
        counters.skipped_secret += 1
    else:
        counters.skipped_ignored += 1


def _detect_adjacent_manifest(entries: list[os.DirEntry[str]]) -> bool:
    file_names: list[str] = []
    for entry in entries:
        try:
            if not entry.is_symlink() and entry.is_file(follow_symlinks=False):
                file_names.append(entry.name.lower())
        except OSError:
            continue
    return has_project_manifest_name(frozenset(file_names))


class SafeWorkspaceScanner:
    """Walk a workspace safely with 118-language noise pruning and .gitignore support."""

    def __init__(
        self,
        workspace_root: Path | str,
        *,
        settings: MagallanSettings | None = None,
    ) -> None:
        self._root = Path(workspace_root)
        self._settings = settings or load_settings()

    def scan(self) -> WorkspaceScanResult:
        """Scan workspace_root iteratively and return sorted candidates with diagnostics."""
        if not self._root.exists() or not self._root.is_dir():
            raise StorageError(f"Workspace root directory does not exist: {self._root}")
        resolved_root = self._root.resolve()
        ctx = _ScanContext(resolved_root=resolved_root, stack=[(resolved_root, "", ())])
        while ctx.stack:
            abs_dir, rel_dir, parent_rules = ctx.stack.pop()
            self._visit_directory(ctx, abs_dir, rel_dir, parent_rules)
        ctx.candidates.sort(key=lambda entry: entry.relative_path)
        return WorkspaceScanResult(
            candidates=tuple(ctx.candidates),
            stats=ctx.counters.to_contract(),
        )

    def _visit_directory(
        self,
        ctx: _ScanContext,
        abs_dir: Path,
        rel_dir: str,
        parent_rules: tuple[IgnoreRule, ...],
    ) -> None:
        try:
            with os.scandir(abs_dir) as dir_iter:
                entries = sorted(dir_iter, key=lambda entry: entry.name)
        except OSError:
            ctx.counters.skipped_unreadable += 1
            return
        ctx.counters.scanned_dirs += 1
        local_rules = _read_dir_ignore_rules(abs_dir, rel_dir)
        scoped_rules = (*parent_rules, *local_rules) if local_rules else parent_rules
        scope = _DirScope(
            rel_dir=rel_dir,
            scoped_rules=scoped_rules,
            has_manifest=_detect_adjacent_manifest(entries),
        )
        for entry in entries:
            self._process_entry(ctx, entry, scope)
        ctx.stack.extend(reversed(scope.child_dirs))

    def _process_entry(
        self,
        ctx: _ScanContext,
        entry: os.DirEntry[str],
        scope: _DirScope,
    ) -> None:
        rel_path = f"{scope.rel_dir}/{entry.name}" if scope.rel_dir else entry.name
        if entry.is_symlink():
            ctx.counters.skipped_symlink += 1
            return
        try:
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            ctx.counters.skipped_unreadable += 1
            return
        if is_dir:
            if not _is_inside_workspace(entry.path, ctx.resolved_root):
                ctx.counters.skipped_symlink += 1
                return
            pruned, _ = should_prune_directory(
                rel_path,
                has_adjacent_manifest=scope.has_manifest,
                rules=scope.scoped_rules,
            )
            if pruned:
                ctx.counters.pruned_dirs += 1
            else:
                scope.child_dirs.append((Path(entry.path), rel_path, scope.scoped_rules))
            return
        self._process_file(ctx, entry, rel_path, scope.scoped_rules)

    def _process_file(
        self,
        ctx: _ScanContext,
        entry: os.DirEntry[str],
        rel_path: str,
        scoped_rules: tuple[IgnoreRule, ...],
    ) -> None:
        canon = canonical_repo_path(rel_path)
        if canon in ctx.seen_canonical:
            return
        reason = classify_file_redundancy(rel_path, rules=scoped_rules)
        if reason is not None:
            _record_skip_reason(reason, ctx.counters)
            return
        try:
            stat_info = entry.stat(follow_symlinks=False)
        except OSError:
            ctx.counters.skipped_unreadable += 1
            return
        if stat_info.st_size > self._settings.max_file_bytes:
            ctx.counters.skipped_too_large += 1
            return
        if not _is_inside_workspace(entry.path, ctx.resolved_root):
            ctx.counters.skipped_symlink += 1
            return
        language = self._detect_file_language(entry.path, rel_path, ctx.counters)
        if language is None:
            return
        ctx.seen_canonical.add(canon)
        ctx.counters.kept_files += 1
        ctx.candidates.append(
            ScannedFileCandidate(
                relative_path=rel_path,
                language=language,
                size_bytes=stat_info.st_size,
                mtime_ns=stat_info.st_mtime_ns,
            )
        )

    def _detect_file_language(
        self,
        abs_path: str,
        rel_path: str,
        counters: _ScanCounters,
    ) -> str | None:
        quick_lang = detect_language(rel_path)
        suffix = PurePosixPath(rel_path.lower()).suffix
        if quick_lang is None and suffix:
            counters.skipped_unsupported += 1
            return None
        head_bytes = _read_head_bytes(abs_path)
        if head_bytes is None:
            counters.skipped_unreadable += 1
            return None
        if b"\x00" in head_bytes:
            counters.skipped_binary += 1
            return None
        if quick_lang is not None and suffix not in AMBIGUOUS_EXTS_WITH_HEADER:
            return quick_lang
        head_text = head_bytes.decode("utf-8", errors="replace")
        resolved = detect_language(rel_path, head_text)
        if resolved is None:
            counters.skipped_unsupported += 1
        return resolved
