"""Pure watcher event coalescing, path filtering, and DB recovery contracts."""

from collections.abc import Sequence
from enum import StrEnum

from pydantic import Field

from magallan.domain.contracts import MagallanContract
from magallan.domain.indexing.ignore_catalog import has_project_manifest_name, strip_path_parts
from magallan.domain.indexing.ignore_matcher import (
    IgnoreRule,
    classify_file_redundancy,
    should_prune_directory,
)

WATCH_CONTROL_FILENAMES = frozenset({".gitignore", ".magallanignore"})


class FileChangeKind(StrEnum):
    """Normalized filesystem event classification before incremental DB sync."""

    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"


class RawFileEvent(MagallanContract):
    """Single filesystem event relative to workspace root."""

    relative_path: str
    kind: FileChangeKind


class RecoveryMethod(StrEnum):
    """Outcome tier selected by non-destructive SQLite repair and recovery."""

    HEALTHY = "healthy"
    REPAIRED_IN_PLACE = "repaired_in_place"
    RESTORED_BACKUP = "restored_backup"
    REBUILT_FRESH = "rebuilt_fresh"


class RecoveryResult(MagallanContract):
    """Diagnostic summary of database repair or snapshot recovery."""

    method: RecoveryMethod
    preserved_vectors: bool
    detail: str = ""


class IncrementalSyncResult(MagallanContract):
    """Sub-second sync summary for a coalesced batch of changed workspace paths."""

    processed_paths: int = Field(default=0, strict=True, ge=0)
    parsed_files: int = Field(default=0, strict=True, ge=0)
    skipped_unchanged_files: int = Field(default=0, strict=True, ge=0)
    deleted_files: int = Field(default=0, strict=True, ge=0)
    failed_files: int = Field(default=0, strict=True, ge=0)
    embedded_symbols: int = Field(default=0, strict=True, ge=0)
    diagnostics: tuple[str, ...] = ()


def should_watch_relative_path(
    rel_path: str,
    *,
    rules: Sequence[IgnoreRule] = (),
    sibling_names: frozenset[str] = frozenset(),
) -> bool:
    """Return True when rel_path passes ancestor pruning, ignore rules, and secret guards."""
    clean = rel_path.replace("\\", "/").strip("/")
    if not clean:
        return False
    if clean.rsplit("/", maxsplit=1)[-1].lower() in WATCH_CONTROL_FILENAMES:
        return False
    parts = strip_path_parts(clean)
    if len(parts) > 1:
        has_manifest = has_project_manifest_name(sibling_names)
        for depth in range(1, len(parts)):
            ancestor_dir = "/".join(parts[:depth])
            is_last_parent = depth == len(parts) - 1
            pruned, _ = should_prune_directory(
                ancestor_dir,
                has_adjacent_manifest=has_manifest if is_last_parent else False,
                rules=rules,
            )
            if pruned:
                return False
    return classify_file_redundancy(clean, rules=rules) is None


def coalesce_file_events(events: Sequence[RawFileEvent]) -> tuple[str, ...]:
    """Collapse noisy burst events (including atomic save delete+add) into sorted paths."""
    unique_paths: set[str] = set()
    for event in events:
        clean = event.relative_path.replace("\\", "/").strip("/")
        if clean:
            unique_paths.add(clean)
    return tuple(sorted(unique_paths))
