"""Workspace root resolution and shallow codebase signal detection for MCP safety."""

import os
from collections import deque
from pathlib import Path

from magallan.adapters.filesystem import SafeWorkspaceScanner
from magallan.adapters.storage import SqliteIndexStore
from magallan.app.indexing_service import IndexingDependencies, IndexingService
from magallan.config import MagallanSettings
from magallan.domain.indexing import (
    IndexingMode,
    has_codebase_manifest_entry,
    is_dangerous_broad_root,
    should_prune_directory,
)
from magallan.domain.parsing import detect_language
from magallan.errors import ConfigurationError

MAX_PROBE_DEPTH = 3
MAX_PROBE_ENTRIES = 1200


def is_real_codebase_dir(candidate_root: Path, settings: MagallanSettings) -> bool:
    """Return True when candidate_root holds an index DB, VCS/manifest marker, or code."""
    if SqliteIndexStore(candidate_root, settings=settings).health().db_exists:
        return True
    queue: deque[tuple[Path, int]] = deque([(candidate_root, 0)])
    inspected = 0
    while queue and inspected < MAX_PROBE_ENTRIES:
        current_dir, depth = queue.popleft()
        try:
            with os.scandir(current_dir) as entries:
                for entry in entries:
                    inspected += 1
                    if inspected > MAX_PROBE_ENTRIES:
                        return False
                    entry_name = entry.name
                    if has_codebase_manifest_entry(entry_name):
                        return True
                    is_dir = entry.is_dir(follow_symlinks=False)
                    if is_dir:
                        if depth < MAX_PROBE_DEPTH and not should_prune_directory(entry_name)[0]:
                            queue.append((Path(entry.path), depth + 1))
                    elif detect_language(entry_name, "") is not None:
                        return True
        except OSError:
            continue
    return False


def resolve_safe_codebase_root(
    raw_root: str | Path | None = None,
    *,
    settings: MagallanSettings,
    default_root: Path | None = None,
    home_dir: Path | None = None,
) -> Path:
    """Resolve and validate a workspace directory blocking broad personal or system roots."""
    env_root = os.environ.get("MAGALLAN_WORKSPACE", "").strip()
    chosen: str | Path = (
        raw_root
        if raw_root is not None and str(raw_root).strip()
        else (env_root or default_root or Path.cwd())
    )
    resolved = Path(chosen).expanduser().resolve(strict=False)
    if not resolved.exists() or not resolved.is_dir():
        raise ConfigurationError(
            f"Workspace directory does not exist: {resolved}",
            code="missing_workspace_root",
        )
    blocked, reason = is_dangerous_broad_root(resolved, home_dir=home_dir)
    if blocked:
        raise ConfigurationError(
            f"{reason}. Open a specific codebase folder or pass workspace_root.",
            code="blocked_broad_root",
        )
    if not is_real_codebase_dir(resolved, settings):
        raise ConfigurationError(
            f"Directory does not contain a recognized repository or code files: {resolved}",
            code="not_a_codebase",
        )
    return resolved


def ensure_workspace_indexed(
    workspace_root: Path,
    settings: MagallanSettings,
    *,
    auto_index_max_files: int,
    allow_auto_index: bool = False,
    deps_factory: object = None,
) -> str | None:
    """Return an ask-first prompt when unindexed unless auto-indexing is explicitly enabled."""
    with SqliteIndexStore(workspace_root, settings=settings) as store:
        health = store.health()
        if health.is_healthy and health.total_files > 0:
            return None
    scan_result = SafeWorkspaceScanner(workspace_root, settings=settings).scan()
    candidate_count = len(scan_result.candidates)
    if candidate_count == 0:
        return "Workspace has zero supported code files to index."
    if not allow_auto_index:
        return (
            f"This workspace is not indexed yet ({candidate_count} source files found). "
            "Do NOT run indexing automatically. Ask the user which mode they want:\n"
            "  - Fast Mode (`magallan index --mode fast`): instant exact + AST search\n"
            "  - Smart Mode (`magallan index --mode smart`): adds local AI meaning search"
        )
    if candidate_count > auto_index_max_files:
        return (
            f"Large workspace ({candidate_count} source files exceeds MCP auto-index cap "
            f"{auto_index_max_files}). Run `magallan index` first so queries stay fast."
        )
    custom_deps = deps_factory(workspace_root) if callable(deps_factory) else None
    if not isinstance(custom_deps, IndexingDependencies):
        custom_deps = IndexingDependencies()
    with IndexingService(workspace_root, settings=settings, deps=custom_deps) as indexer:
        indexer.index(IndexingMode.INSTANT)
    return None
