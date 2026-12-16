"""Sub-second preflight workspace scanner with time-bounded tree extrapolation."""

import os
import random
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem.workspace_scanner import (
    _detect_adjacent_manifest,
    _is_inside_workspace,
    _read_dir_ignore_rules,
)
from magallan.config import MagallanSettings, StorageError, load_settings
from magallan.domain.indexing import (
    IgnoreRule,
    classify_file_redundancy,
    is_transient_editor_temp_path,
    is_watch_control_path,
    should_prune_directory,
)
from magallan.domain.parsing import detect_language

_DEFAULT_BFS_BUDGET_SECONDS = 0.50
_DEFAULT_TOTAL_BUDGET_SECONDS = 0.85
_MAX_SAMPLE_WALKS = 64
_MAX_WALK_DEPTH = 32


@dataclass(frozen=True, slots=True)
class PreflightScanSummary:
    """Fast file count and total source size obtained in under one second."""

    total_files: int
    total_source_bytes: int
    is_sampled: bool = False


@dataclass
class _DirScanResult:
    kept_files: int
    kept_bytes: int
    child_dirs: list[tuple[Path, str, tuple[IgnoreRule, ...]]]


def _measure_kept_file_bytes(
    entry: os.DirEntry[str],
    rel_path: str,
    scoped_rules: tuple[IgnoreRule, ...],
    max_file_bytes: int,
) -> int | None:
    if classify_file_redundancy(rel_path, rules=scoped_rules) is not None:
        return None
    if detect_language(rel_path) is None:
        return None
    try:
        file_size = entry.stat(follow_symlinks=False).st_size
    except OSError:
        return None
    return file_size if file_size <= max_file_bytes else None


def _scan_one_dir_fast(
    abs_dir: Path,
    rel_dir: str,
    parent_rules: tuple[IgnoreRule, ...],
    settings: MagallanSettings,
    resolved_root: Path,
) -> _DirScanResult:
    try:
        with os.scandir(abs_dir) as dir_iter:
            entries = list(dir_iter)
    except OSError:
        return _DirScanResult(kept_files=0, kept_bytes=0, child_dirs=[])

    local_rules = _read_dir_ignore_rules(abs_dir, rel_dir)
    scoped_rules = (*parent_rules, *local_rules) if local_rules else parent_rules
    has_manifest = _detect_adjacent_manifest(entries)
    kept_files, kept_bytes = 0, 0
    child_dirs: list[tuple[Path, str, tuple[IgnoreRule, ...]]] = []
    for entry in entries:
        if entry.is_symlink():
            continue
        rel_path = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
        try:
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            continue
        if is_dir:
            if _is_inside_workspace(entry.path, resolved_root):
                pruned, _ = should_prune_directory(
                    rel_path, has_adjacent_manifest=has_manifest, rules=scoped_rules
                )
                if not pruned:
                    child_dirs.append((Path(entry.path), rel_path, scoped_rules))
            continue
        measured = _measure_kept_file_bytes(entry, rel_path, scoped_rules, settings.max_file_bytes)
        if measured is not None:
            kept_files += 1
            kept_bytes += measured
    return _DirScanResult(kept_files=kept_files, kept_bytes=kept_bytes, child_dirs=child_dirs)


def _sample_one_subtree(
    start_node: tuple[Path, str, tuple[IgnoreRule, ...]],
    settings: MagallanSettings,
    resolved_root: Path,
    rng: random.Random,
    deadline: float,
) -> tuple[float, float]:
    weight = 1.0
    walk_files = 0.0
    walk_bytes = 0.0
    abs_dir, rel_dir, rules = start_node
    for _depth in range(_MAX_WALK_DEPTH):
        if time.monotonic() >= deadline:
            break
        dir_summary = _scan_one_dir_fast(abs_dir, rel_dir, rules, settings, resolved_root)
        walk_files += weight * dir_summary.kept_files
        walk_bytes += weight * dir_summary.kept_bytes
        if not dir_summary.child_dirs:
            break
        weight *= len(dir_summary.child_dirs)
        abs_dir, rel_dir, rules = rng.choice(dir_summary.child_dirs)
    return walk_files, walk_bytes


def _snapshot_file_meta(
    entry: os.DirEntry[str],
    rel_path: str,
    scoped_rules: tuple[IgnoreRule, ...],
    max_file_bytes: int,
) -> tuple[int, int] | None:
    if is_transient_editor_temp_path(rel_path):
        return None
    try:
        stat_meta = entry.stat(follow_symlinks=False)
    except OSError:
        return None
    if is_watch_control_path(rel_path):
        return stat_meta.st_mtime_ns, stat_meta.st_size
    if (
        classify_file_redundancy(rel_path, rules=scoped_rules) is None
        and detect_language(rel_path) is not None
        and stat_meta.st_size <= max_file_bytes
    ):
        return stat_meta.st_mtime_ns, stat_meta.st_size
    return None


def _visit_watch_snapshot_dir(
    abs_dir: Path,
    rel_dir: str,
    parent_rules: tuple[IgnoreRule, ...],
    bounds: tuple[Path, int],
) -> tuple[dict[str, tuple[int, int]], list[tuple[Path, str, tuple[IgnoreRule, ...]]]]:
    resolved_root, max_file_bytes = bounds
    try:
        with os.scandir(abs_dir) as dir_iter:
            entries = list(dir_iter)
    except OSError:
        return {}, []
    local_rules = _read_dir_ignore_rules(abs_dir, rel_dir)
    scoped_rules = (*parent_rules, *local_rules) if local_rules else parent_rules
    has_manifest = _detect_adjacent_manifest(entries)
    snap: dict[str, tuple[int, int]] = {}
    children: list[tuple[Path, str, tuple[IgnoreRule, ...]]] = []
    for entry in entries:
        if entry.is_symlink():
            continue
        rel_path = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
        try:
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            continue
        if is_dir:
            if (
                _is_inside_workspace(entry.path, resolved_root)
                and not (
                    should_prune_directory(
                        rel_path, has_adjacent_manifest=has_manifest, rules=scoped_rules
                    )[0]
                )
            ):
                children.append((Path(entry.path), rel_path, scoped_rules))
            continue
        meta = _snapshot_file_meta(entry, rel_path, scoped_rules, max_file_bytes)
        if meta is not None:
            snap[rel_path] = meta
    return snap, children


def take_fast_watch_snapshot(root: Path, max_file_bytes: int) -> dict[str, tuple[int, int]]:
    """Collect mtime and size metadata across kept source and ignore files without reading them."""
    if not root.exists() or not root.is_dir():
        return {}
    resolved_root = root.resolve()
    snap: dict[str, tuple[int, int]] = {}
    queue: deque[tuple[Path, str, tuple[IgnoreRule, ...]]] = deque([(resolved_root, "", ())])
    while queue:
        abs_dir, rel_dir, parent_rules = queue.popleft()
        dir_snap, children = _visit_watch_snapshot_dir(
            abs_dir, rel_dir, parent_rules, (resolved_root, max_file_bytes)
        )
        snap.update(dir_snap)
        queue.extend(children)
    return snap


def _extrapolate_remaining_frontier(
    frontier: list[tuple[Path, str, tuple[IgnoreRule, ...]]],
    settings: MagallanSettings,
    resolved_root: Path,
    deadline: float,
) -> tuple[int, int]:
    rng = random.Random(42)
    sample_count = min(_MAX_SAMPLE_WALKS, len(frontier))
    picks = rng.sample(frontier, sample_count) if sample_count < len(frontier) else frontier
    total_walk_files = 0.0
    total_walk_bytes = 0.0
    completed = 0
    for node in picks:
        if completed > 0 and time.monotonic() >= deadline:
            break
        walk_files, walk_bytes = _sample_one_subtree(node, settings, resolved_root, rng, deadline)
        total_walk_files += walk_files
        total_walk_bytes += walk_bytes
        completed += 1
    if completed == 0:
        return 0, 0
    mean_files = total_walk_files / completed
    mean_bytes = total_walk_bytes / completed
    return round(len(frontier) * mean_files), round(len(frontier) * mean_bytes)


def preflight_scan_workspace(
    workspace_root: Path | str,
    *,
    settings: MagallanSettings | None = None,
    bfs_budget_seconds: float = _DEFAULT_BFS_BUDGET_SECONDS,
    total_budget_seconds: float = _DEFAULT_TOTAL_BUDGET_SECONDS,
) -> PreflightScanSummary:
    """Estimate or count indexable files and bytes in strictly under one second."""
    root_path = Path(workspace_root)
    if not root_path.exists() or not root_path.is_dir():
        raise StorageError(f"Workspace root directory does not exist: {root_path}")
    resolved_root = root_path.resolve()
    cfg = settings or load_settings()
    started = time.monotonic()
    bfs_deadline = started + max(0.0, bfs_budget_seconds)
    total_deadline = started + max(bfs_budget_seconds, total_budget_seconds)

    queue: deque[tuple[Path, str, tuple[IgnoreRule, ...]]] = deque([(resolved_root, "", ())])
    exact_files = 0
    exact_bytes = 0
    visited_dirs = 0
    while queue:
        if visited_dirs > 0 and time.monotonic() >= bfs_deadline:
            break
        abs_dir, rel_dir, rules = queue.popleft()
        dir_summary = _scan_one_dir_fast(abs_dir, rel_dir, rules, cfg, resolved_root)
        visited_dirs += 1
        exact_files += dir_summary.kept_files
        exact_bytes += dir_summary.kept_bytes
        queue.extend(dir_summary.child_dirs)

    if not queue:
        return PreflightScanSummary(
            total_files=exact_files, total_source_bytes=exact_bytes, is_sampled=False
        )
    extra_files, extra_bytes = _extrapolate_remaining_frontier(
        list(queue), cfg, resolved_root, total_deadline
    )
    return PreflightScanSummary(
        total_files=exact_files + extra_files,
        total_source_bytes=exact_bytes + extra_bytes,
        is_sampled=True,
    )
