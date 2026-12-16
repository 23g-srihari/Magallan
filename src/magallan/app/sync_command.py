"""Shared application orchestration for magallan sync across CLI and IDEs."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem._editor_targets import validate_uninit_workspace
from magallan.adapters.storage import WorkspaceJobLock, resolve_workspace_storage_settings
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.app._sync_helpers import (
    build_sync_stub,
    check_sync_preconditions,
    check_sync_ssd_budget,
    collect_sync_rel_paths,
    measure_sync_inputs,
    record_stopped_checkpoint,
)
from magallan.app.compact_command import maybe_auto_compact_workspace
from magallan.app.index_command import (
    format_cli_mode_name,
    load_safe_checkpoint,
    measure_db_files_bytes,
    normalize_cli_mode,
)
from magallan.app.indexing_service import IndexingDependencies, IndexingService
from magallan.domain.contracts import IndexHealth
from magallan.domain.indexing import (
    CheckpointStatus,
    IncrementalSyncResult,
    IndexingMode,
    IndexingProgress,
    IndexingRunResult,
    SyncCliStatus,
    SyncCommandOutcome,
)
from magallan.errors import ModelUnavailableError


@dataclass(frozen=True, slots=True)
class SyncCommandOptions:
    """Bundled inputs for syncing workspace changes incrementally."""

    workspace_root: Path
    paths: tuple[str, ...] = ()
    requested_mode: str | None = None
    use_local: bool = False
    data_dir_override: Path | None = None
    deps_factory: Callable[[Path], IndexingDependencies] | None = None
    on_progress: Callable[[IndexingProgress], None] | None = None
    pause_requested: Callable[[], bool] | None = None
    home_dir: Path | None = None


def _format_run_outcome(
    run_summary: IndexingRunResult,
    health: IndexHealth,
    meta: tuple[str, str, str],
    mode_label: str,
    timing: tuple[float, int],
) -> SyncCommandOutcome:
    elapsed, db_bytes = timing
    if run_summary.paused:
        return SyncCommandOutcome(
            status=SyncCliStatus.PAUSED,
            mode=mode_label,
            workspace_root=meta[0],
            storage_mode=meta[1],
            db_path=meta[2],
            message="Sync paused safely. Run 'magallan resume' later to continue.",
            total_files=health.total_files,
            parsed_files=run_summary.parsed_files,
            deleted_files=run_summary.deleted_files,
            skipped_unchanged_files=run_summary.skipped_unchanged_files,
            failed_files=run_summary.failed_files,
            embedded_symbols=run_summary.embedded_symbols,
            provider_used=run_summary.provider_used,
            elapsed_seconds=elapsed,
            db_size_bytes=db_bytes,
            diagnostics=run_summary.diagnostics,
        )
    if run_summary.checkpoint.status == CheckpointStatus.FAILED:
        err_msg = run_summary.diagnostics[0] if run_summary.diagnostics else "Sync failed."
        return SyncCommandOutcome(
            status=SyncCliStatus.FAILED,
            mode=mode_label,
            workspace_root=meta[0],
            storage_mode=meta[1],
            db_path=meta[2],
            message=err_msg,
            total_files=health.total_files,
            parsed_files=run_summary.parsed_files,
            deleted_files=run_summary.deleted_files,
            skipped_unchanged_files=run_summary.skipped_unchanged_files,
            failed_files=run_summary.failed_files,
            embedded_symbols=health.embedded_symbols,
            provider_used=run_summary.provider_used,
            elapsed_seconds=elapsed,
            db_size_bytes=db_bytes,
            diagnostics=run_summary.diagnostics,
        )
    changed = run_summary.parsed_files + run_summary.deleted_files + run_summary.embedded_symbols
    is_clean = changed == 0 and run_summary.failed_files == 0
    return SyncCommandOutcome(
        status=SyncCliStatus.UP_TO_DATE if is_clean else SyncCliStatus.SYNCED,
        mode=mode_label,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        scope="repo",
        message=(
            f"Already up to date ({health.total_files} files, 0 changed)."
            if is_clean
            else f"Synced {run_summary.parsed_files} updated, {run_summary.deleted_files} deleted."
        ),
        total_files=health.total_files,
        parsed_files=run_summary.parsed_files,
        deleted_files=run_summary.deleted_files,
        skipped_unchanged_files=run_summary.skipped_unchanged_files,
        failed_files=run_summary.failed_files,
        embedded_symbols=run_summary.embedded_symbols,
        provider_used=run_summary.provider_used,
        elapsed_seconds=elapsed,
        db_size_bytes=db_bytes,
        diagnostics=run_summary.diagnostics,
    )


def _format_paths_outcome(
    inc_summary: IncrementalSyncResult,
    health: IndexHealth,
    meta: tuple[str, str, str],
    mode_label: str,
    timing: tuple[float, int],
) -> SyncCommandOutcome:
    elapsed, db_bytes = timing
    changed = inc_summary.parsed_files + inc_summary.deleted_files + inc_summary.embedded_symbols
    is_clean = changed == 0 and inc_summary.failed_files == 0
    return SyncCommandOutcome(
        status=SyncCliStatus.UP_TO_DATE if is_clean else SyncCliStatus.SYNCED,
        mode=mode_label,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        scope="paths",
        message=(
            f"Already up to date ({health.total_files} files, 0 changed)."
            if is_clean
            else f"Synced {inc_summary.parsed_files} updated, {inc_summary.deleted_files} deleted."
        ),
        total_files=health.total_files,
        parsed_files=inc_summary.parsed_files,
        deleted_files=inc_summary.deleted_files,
        skipped_unchanged_files=inc_summary.skipped_unchanged_files,
        failed_files=inc_summary.failed_files,
        embedded_symbols=inc_summary.embedded_symbols,
        elapsed_seconds=elapsed,
        db_size_bytes=db_bytes,
        diagnostics=inc_summary.diagnostics,
    )


def _execute_sync(
    resolved: Path,
    options: SyncCommandOptions,
    deps: IndexingDependencies,
    target_mode: IndexingMode,
    plan_meta: tuple[tuple[str, ...], bool, tuple[str, str, str]],
) -> SyncCommandOutcome:
    rel_paths, force_repo_scope, meta = plan_meta
    mode_label = format_cli_mode_name(target_mode)
    cfg, _, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=True,
    )
    started = time.monotonic()
    with WorkspaceJobLock(db_path) as acquired:
        if not acquired:
            return build_sync_stub(
                SyncCliStatus.FAILED,
                mode_label,
                meta,
                "Indexing is already running in this workspace. Wait or run 'magallan pause'.",
                scope="repo" if force_repo_scope else "paths",
            )
        try:
            with IndexingService(resolved, settings=cfg, deps=deps) as svc:
                if force_repo_scope:
                    run_summary = svc.index(
                        target_mode,
                        pause_requested=options.pause_requested,
                        on_progress=options.on_progress,
                    )
                    inc_summary = None
                else:
                    run_summary = None
                    inc_summary = svc.sync_paths(rel_paths, mode=target_mode)
        except ModelUnavailableError as exc:
            after = inspect_db_readonly(db_path, cfg)
            return SyncCommandOutcome(
                status=SyncCliStatus.FAILED,
                mode=mode_label,
                workspace_root=meta[0],
                storage_mode=meta[1],
                db_path=meta[2],
                scope="repo" if force_repo_scope else "paths",
                message=(
                    f"Smart mode AI model unavailable ({exc}). Existing text index "
                    f"({after.total_files} files) is intact; run 'magallan doctor' to inspect."
                ),
                total_files=after.total_files,
                embedded_symbols=after.embedded_symbols,
                elapsed_seconds=round(max(0.0, time.monotonic() - started), 2),
                db_size_bytes=measure_db_files_bytes(db_path),
                diagnostics=(str(exc),),
            )
    elapsed = round(max(0.0, time.monotonic() - started), 2)
    after = inspect_db_readonly(db_path, cfg)
    if run_summary is not None:
        if not run_summary.paused and run_summary.checkpoint.status != CheckpointStatus.FAILED:
            maybe_auto_compact_workspace(resolved, cfg, free_bytes_fn=deps.free_bytes_fn)
            after = inspect_db_readonly(db_path, cfg)
        return _format_run_outcome(
            run_summary, after, meta, mode_label, (elapsed, measure_db_files_bytes(db_path))
        )
    assert inc_summary is not None
    if inc_summary.failed_files == 0:
        maybe_auto_compact_workspace(resolved, cfg, free_bytes_fn=deps.free_bytes_fn)
        after = inspect_db_readonly(db_path, cfg)
    return _format_paths_outcome(
        inc_summary, after, meta, mode_label, (elapsed, measure_db_files_bytes(db_path))
    )


def sync_workspace(options: SyncCommandOptions) -> SyncCommandOutcome:
    """Incrementally sync changed, added, or deleted files across a workspace or paths."""
    resolved = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    if options.requested_mode is not None:
        normalize_cli_mode(options.requested_mode)
    settings_ro, record, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    meta = (record.workspace_root, record.storage_mode, db_path.as_posix())
    health = inspect_db_readonly(db_path, settings_ro)
    checkpoint = load_safe_checkpoint(resolved, settings_ro, health)
    target_mode, blocked = check_sync_preconditions(
        health, checkpoint, options.requested_mode, meta
    )
    if blocked is not None or target_mode is None:
        assert blocked is not None
        return blocked

    deps = (
        options.deps_factory(resolved)
        if options.deps_factory is not None
        else IndexingDependencies()
    )
    rel_paths, force_repo_scope = (
        collect_sync_rel_paths(resolved, options.paths, settings_ro, deps)
        if options.paths
        else ((), True)
    )
    candidate_count, source_bytes, free_bytes = measure_sync_inputs(
        resolved, settings_ro, deps, (rel_paths, force_repo_scope), db_path
    )
    if not force_repo_scope and not rel_paths:
        return SyncCommandOutcome(
            status=SyncCliStatus.UP_TO_DATE,
            mode=format_cli_mode_name(target_mode),
            workspace_root=meta[0],
            storage_mode=meta[1],
            db_path=meta[2],
            scope="paths",
            message=f"Already up to date ({health.total_files} files, 0 changed).",
            total_files=health.total_files,
            db_size_bytes=measure_db_files_bytes(db_path),
        )
    ssd_blocked = check_sync_ssd_budget(
        target_mode, (candidate_count, source_bytes), free_bytes, meta
    )
    if ssd_blocked is not None:
        record_stopped_checkpoint(resolved, settings_ro, target_mode, ssd_blocked.message)
        return ssd_blocked

    return _execute_sync(resolved, options, deps, target_mode, (rel_paths, force_repo_scope, meta))


__all__ = ["SyncCommandOptions", "sync_workspace"]
