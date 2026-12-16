"""Internal path-collection, mode-lock, and SSD budget helpers for magallan sync."""

import os
import shutil
from collections.abc import Sequence
from pathlib import Path

from magallan.adapters.embeddings.gpu_probe import detect_gpu_provider_candidates
from magallan.adapters.filesystem import SafeWorkspaceScanner, preflight_scan_workspace
from magallan.adapters.storage import SqliteCheckpointStore, SqliteIndexStore
from magallan.app.index_command import (
    format_cli_mode_name,
    normalize_cli_mode,
    resolve_existing_index_mode,
)
from magallan.app.indexing_service import IndexingDependencies
from magallan.clock import utc_now
from magallan.config import MagallanSettings
from magallan.domain.contracts import IndexHealth
from magallan.domain.indexing import (
    PHASE1_SSD_BUFFER_BYTES,
    PHASE2_SSD_BUFFER_BYTES,
    CheckpointStatus,
    IndexingCheckpoint,
    IndexingMode,
    SyncCliStatus,
    SyncCommandOutcome,
    check_ssd_free_space,
    estimate_indexing_plan,
    fail_checkpoint,
    start_checkpoint,
)
from magallan.errors import ConfigurationError, StorageError


def build_sync_stub(
    status: SyncCliStatus,
    mode_label: str,
    meta: tuple[str, str, str],
    message: str,
    *,
    scope: str = "repo",
) -> SyncCommandOutcome:
    """Create a concise SyncCommandOutcome for preconditions or failures."""
    return SyncCommandOutcome(
        status=status,
        mode=mode_label,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        scope=scope,
        message=message,
    )


def resolve_target_sync_mode(
    existing_mode: str,
    requested_mode: str | None,
) -> tuple[IndexingMode | None, str]:
    """Enforce Fast->Fast and Smart->Smart mode lock once a codebase has been indexed."""
    if existing_mode in {"fast", "smart"}:
        if requested_mode is not None:
            requested_label = format_cli_mode_name(normalize_cli_mode(requested_mode))
            if requested_label != existing_mode:
                hint = (
                    "Run 'magallan index --mode smart' to upgrade."
                    if existing_mode == "fast"
                    else "Run 'magallan rebuild --mode fast' to switch to Fast."
                )
                return (
                    None,
                    f"This codebase is set to {existing_mode.title()} mode — sync runs in "
                    f"{existing_mode.title()} mode only. {hint}",
                )
        locked = IndexingMode.INSTANT if existing_mode == "fast" else IndexingMode.SHORT_CARD_AI
        return locked, ""
    return normalize_cli_mode(requested_mode), ""


def check_sync_preconditions(
    health: IndexHealth,
    checkpoint: IndexingCheckpoint | None,
    requested_mode: str | None,
    meta: tuple[str, str, str],
) -> tuple[IndexingMode | None, SyncCommandOutcome | None]:
    """Guard corrupt DBs, paused checkpoints, and locked Fast/Smart mode mismatches."""
    existing_mode = resolve_existing_index_mode(health, checkpoint)
    if existing_mode == "corrupt":
        return None, build_sync_stub(
            SyncCliStatus.CORRUPT_DB,
            format_cli_mode_name(normalize_cli_mode(requested_mode)),
            meta,
            "Existing index DB is damaged. Run 'magallan restore' or 'magallan rebuild'.",
        )
    if checkpoint is not None and checkpoint.status in {
        CheckpointStatus.PAUSED,
        CheckpointStatus.RUNNING,
    }:
        cp_mode = format_cli_mode_name(checkpoint.mode)
        return None, build_sync_stub(
            SyncCliStatus.PAUSED_EXISTS,
            cp_mode,
            meta,
            f"Previous {cp_mode} job stopped at phase {checkpoint.phase}. "
            "Run 'magallan resume' to continue, or 'magallan rebuild' to start fresh.",
        )
    if existing_mode == "none":
        return None, build_sync_stub(
            SyncCliStatus.NOT_INDEXED,
            "none",
            meta,
            "This workspace is not indexed yet. Run 'magallan index' first.",
        )
    target_mode, lock_err = resolve_target_sync_mode(existing_mode, requested_mode)
    if target_mode is None:
        return None, build_sync_stub(SyncCliStatus.MODE_LOCKED, existing_mode, meta, lock_err)
    return target_mode, None


def collect_sync_rel_paths(
    resolved: Path,
    raw_paths: Sequence[str],
    settings: MagallanSettings,
    deps: IndexingDependencies,
) -> tuple[tuple[str, ...], bool]:
    """Validate explicit paths stay inside repo root and expand directory targets cleanly."""
    scanner = deps.scanner or SafeWorkspaceScanner(resolved, settings=settings)
    dir_prefixes: list[str] = []
    rel_list: list[str] = []
    for raw_item in raw_paths:
        stripped = raw_item.strip()
        if not stripped:
            continue
        candidate = Path(stripped)
        abs_target = (candidate if candidate.is_absolute() else (resolved / candidate)).resolve(
            strict=False
        )
        try:
            rel_posix = abs_target.relative_to(resolved).as_posix()
        except ValueError as exc:
            raise ConfigurationError(
                f"Sync path must stay inside workspace: {raw_item!r}",
                code="sync_path_outside_workspace",
            ) from exc
        if rel_posix == ".":
            return (), True
        if abs_target.is_dir():
            dir_prefixes.append(f"{rel_posix.rstrip('/')}/")
        else:
            rel_list.append(rel_posix)
    if dir_prefixes:
        for cand in scanner.scan().candidates:
            if any(cand.relative_path.startswith(pref) for pref in dir_prefixes):
                rel_list.append(cand.relative_path)
        rel_list.extend(_list_indexed_under_prefixes(resolved, settings, deps, dir_prefixes))
    return tuple(dict.fromkeys(rel_list)), False


def _list_indexed_under_prefixes(
    resolved: Path,
    settings: MagallanSettings,
    deps: IndexingDependencies,
    prefixes: Sequence[str],
) -> list[str]:
    if deps.store is not None:
        return []
    store = SqliteIndexStore(resolved, settings=settings)
    try:
        stored_files = store.list_indexed_files()
    finally:
        store.close()
    return [rel for rel in stored_files if any(rel.startswith(pref) for pref in prefixes)]


def measure_sync_inputs(
    resolved: Path,
    settings_ro: MagallanSettings,
    deps: IndexingDependencies,
    scope: tuple[tuple[str, ...], bool],
    db_path: Path,
) -> tuple[int, int, int]:
    """Compute candidate count, total source bytes, and free SSD bytes before sync."""
    rel_paths, force_repo_scope = scope
    if force_repo_scope:
        if deps.scanner is not None:
            scan_candidates = deps.scanner.scan().candidates
            candidate_count = len(scan_candidates)
            source_bytes = sum(cand.size_bytes for cand in scan_candidates)
        else:
            preflight = preflight_scan_workspace(resolved, settings=settings_ro)
            candidate_count = preflight.total_files
            source_bytes = preflight.total_source_bytes
    else:
        candidate_count = len(rel_paths)
        source_bytes = sum(
            (resolved / rel).stat().st_size for rel in rel_paths if (resolved / rel).is_file()
        )
    free_target = db_path.parent if db_path.parent.exists() else resolved
    free_bytes = (
        deps.free_bytes_fn()
        if deps.free_bytes_fn is not None
        else shutil.disk_usage(free_target).free
    )
    return candidate_count, source_bytes, free_bytes


def check_sync_ssd_budget(
    target_mode: IndexingMode,
    counts: tuple[int, int],
    free_bytes: int,
    meta: tuple[str, str, str],
) -> SyncCommandOutcome | None:
    """Verify free disk bytes cover size-weighted DB growth plus 500 MB / 100 MB buffer."""
    file_count, total_source_bytes = counts
    est = estimate_indexing_plan(
        file_count,
        total_source_bytes=total_source_bytes,
        cpu_cores=os.cpu_count(),
        has_gpu=bool(detect_gpu_provider_candidates()),
    )
    if target_mode == IndexingMode.SHORT_CARD_AI:
        ssd = check_ssd_free_space(
            free_bytes, est.estimated_db_bytes, buffer_bytes=PHASE2_SSD_BUFFER_BYTES
        )
    else:
        ssd = check_ssd_free_space(
            free_bytes, est.estimated_phase1_bytes, buffer_bytes=PHASE1_SSD_BUFFER_BYTES
        )
    if ssd.allowed:
        return None
    return build_sync_stub(
        SyncCliStatus.FAILED,
        format_cli_mode_name(target_mode),
        meta,
        ssd.reason,
    )


def record_stopped_checkpoint(
    workspace_root: Path,
    settings: MagallanSettings,
    target_mode: IndexingMode,
    reason: str,
) -> None:
    """Persist stop reason and timestamp when sync or watch halts unexpectedly."""
    try:
        cp_store = SqliteCheckpointStore(workspace_root, settings=settings)
        existing = cp_store.load_checkpoint()
        base = existing or start_checkpoint(target_mode, total_files=0, updated_at=utc_now())
        stopped = fail_checkpoint(
            base.model_copy(update={"mode": target_mode}),
            updated_at=utc_now(),
            note=reason,
        )
        cp_store.save_checkpoint(stopped)
    except (StorageError, OSError):
        return
