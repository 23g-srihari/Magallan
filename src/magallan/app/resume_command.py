"""Shared application orchestration for magallan resume across CLI and IDEs."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem._editor_targets import validate_uninit_workspace
from magallan.adapters.storage import (
    WorkspaceJobLock,
    is_workspace_job_active,
    resolve_workspace_storage_settings,
)
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.app._sync_helpers import (
    check_sync_ssd_budget,
    measure_sync_inputs,
    record_stopped_checkpoint,
)
from magallan.app.index_command import (
    format_cli_mode_name,
    load_safe_checkpoint,
    measure_db_files_bytes,
    normalize_cli_mode,
)
from magallan.app.indexing_service import IndexingDependencies, IndexingService
from magallan.config import MagallanSettings
from magallan.domain.contracts import IndexHealth
from magallan.domain.indexing import (
    CheckpointStatus,
    IndexingCheckpoint,
    IndexingMode,
    IndexingProgress,
    IndexingRunResult,
    ResumeCliStatus,
    ResumeCommandOutcome,
)
from magallan.errors import ModelUnavailableError


@dataclass(frozen=True, slots=True)
class ResumeCommandOptions:
    """Bundled inputs for resuming a paused, crashed, or stopped index job."""

    workspace_root: Path
    requested_mode: str | None = None
    use_local: bool = False
    data_dir_override: Path | None = None
    deps_factory: Callable[[Path], IndexingDependencies] | None = None
    on_progress: Callable[[IndexingProgress], None] | None = None
    pause_requested: Callable[[], bool] | None = None
    home_dir: Path | None = None


def _stub_resume_outcome(
    status: ResumeCliStatus,
    mode: str,
    meta: tuple[str, str, str],
    message: str,
    *,
    phase: int = 0,
) -> ResumeCommandOutcome:
    return ResumeCommandOutcome(
        status=status,
        mode=mode,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        phase=phase,
        message=message,
    )


def _check_resume_preconditions(
    health: IndexHealth,
    checkpoint: IndexingCheckpoint | None,
    requested_mode: str | None,
    meta: tuple[str, str, str],
) -> tuple[IndexingMode | None, ResumeCommandOutcome | None]:
    if health.db_exists and not health.is_healthy:
        return None, _stub_resume_outcome(
            ResumeCliStatus.CORRUPT_DB,
            "none",
            meta,
            "Index DB is damaged. Run 'magallan restore' or 'magallan rebuild'.",
        )
    if not health.db_exists and checkpoint is None:
        return None, _stub_resume_outcome(
            ResumeCliStatus.NOT_INDEXED,
            "none",
            meta,
            "This workspace is not indexed yet. Run 'magallan index' first.",
        )
    active, pid = is_workspace_job_active(Path(meta[2]))
    if active:
        pid_note = f" (PID {pid})" if pid is not None else ""
        return None, _stub_resume_outcome(
            ResumeCliStatus.ALREADY_RUNNING,
            format_cli_mode_name(checkpoint.mode) if checkpoint else "none",
            meta,
            f"Indexing is already running in this workspace{pid_note}. "
            "Wait for it to finish or run 'magallan pause' first.",
        )
    if checkpoint is None or checkpoint.status in {
        CheckpointStatus.COMPLETED,
        CheckpointStatus.IDLE,
    }:
        mode_str = format_cli_mode_name(checkpoint.mode) if checkpoint else "fast"
        return None, _stub_resume_outcome(
            ResumeCliStatus.ALREADY_COMPLETE,
            mode_str,
            meta,
            "Index is already complete — nothing to resume. Run 'magallan sync' for recent edits.",
        )
    saved_mode = checkpoint.mode
    target_mode = saved_mode if requested_mode is None else normalize_cli_mode(requested_mode)
    if saved_mode == IndexingMode.SHORT_CARD_AI and target_mode == IndexingMode.INSTANT:
        return None, _stub_resume_outcome(
            ResumeCliStatus.MODE_LOCKED,
            "smart",
            meta,
            "Paused/stopped job is in Smart mode — run 'magallan resume' to continue Smart, "
            "or 'magallan rebuild --mode fast' to switch to Fast.",
            phase=checkpoint.phase,
        )
    return target_mode, None


def _format_resume_result(
    run_summary: IndexingRunResult,
    after: IndexHealth,
    meta: tuple[str, str, str],
    mode_label: str,
    timing: tuple[float, int],
) -> ResumeCommandOutcome:
    elapsed, db_bytes = timing
    if run_summary.paused:
        return ResumeCommandOutcome(
            status=ResumeCliStatus.PAUSED,
            mode=mode_label,
            workspace_root=meta[0],
            storage_mode=meta[1],
            db_path=meta[2],
            phase=run_summary.checkpoint.phase,
            total_files=after.total_files,
            parsed_files=run_summary.parsed_files,
            deleted_files=run_summary.deleted_files,
            skipped_unchanged_files=run_summary.skipped_unchanged_files,
            embedded_symbols=run_summary.embedded_symbols,
            provider_used=run_summary.provider_used,
            elapsed_seconds=elapsed,
            db_size_bytes=db_bytes,
            message="Indexing paused again safely. Run 'magallan resume' later to continue.",
            diagnostics=run_summary.diagnostics,
        )
    if run_summary.checkpoint.status == CheckpointStatus.FAILED:
        err_msg = run_summary.diagnostics[0] if run_summary.diagnostics else "Resume failed."
        return ResumeCommandOutcome(
            status=ResumeCliStatus.FAILED,
            mode=mode_label,
            workspace_root=meta[0],
            storage_mode=meta[1],
            db_path=meta[2],
            phase=run_summary.checkpoint.phase,
            total_files=after.total_files,
            parsed_files=run_summary.parsed_files,
            deleted_files=run_summary.deleted_files,
            skipped_unchanged_files=run_summary.skipped_unchanged_files,
            embedded_symbols=after.embedded_symbols,
            provider_used=run_summary.provider_used,
            elapsed_seconds=elapsed,
            db_size_bytes=db_bytes,
            message=err_msg,
            diagnostics=run_summary.diagnostics,
        )
    return ResumeCommandOutcome(
        status=ResumeCliStatus.RESUMED,
        mode=mode_label,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        phase=run_summary.checkpoint.phase,
        total_files=after.total_files,
        parsed_files=run_summary.parsed_files,
        deleted_files=run_summary.deleted_files,
        skipped_unchanged_files=run_summary.skipped_unchanged_files,
        embedded_symbols=run_summary.embedded_symbols,
        provider_used=run_summary.provider_used,
        elapsed_seconds=elapsed,
        db_size_bytes=db_bytes,
        message=f"Resumed cleanly in {mode_label.title()} mode ({after.total_files} files).",
        diagnostics=run_summary.diagnostics,
    )


def _execute_resume(
    resolved: Path,
    options: ResumeCommandOptions,
    deps: IndexingDependencies,
    target_mode: IndexingMode,
    meta: tuple[str, str, str],
) -> ResumeCommandOutcome:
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
            return _stub_resume_outcome(
                ResumeCliStatus.ALREADY_RUNNING,
                mode_label,
                meta,
                "Indexing is already running in this workspace. Wait or run 'magallan pause'.",
            )
        try:
            with IndexingService(resolved, settings=cfg, deps=deps) as svc:
                run_summary = svc.resume(
                    mode_override=target_mode,
                    pause_requested=options.pause_requested,
                    on_progress=options.on_progress,
                )
        except ModelUnavailableError as exc:
            after = inspect_db_readonly(db_path, cfg)
            record_stopped_checkpoint(resolved, cfg, target_mode, f"Smart AI unavailable ({exc})")
            return ResumeCommandOutcome(
                status=ResumeCliStatus.FAILED,
                mode=mode_label,
                workspace_root=meta[0],
                storage_mode=meta[1],
                db_path=meta[2],
                total_files=after.total_files,
                embedded_symbols=after.embedded_symbols,
                elapsed_seconds=round(max(0.0, time.monotonic() - started), 2),
                db_size_bytes=measure_db_files_bytes(db_path),
                message=(
                    f"Smart mode AI model unavailable ({exc}). Existing text index "
                    f"({after.total_files} files) is intact; run 'magallan doctor' to inspect."
                ),
                diagnostics=(str(exc),),
            )
    elapsed = round(max(0.0, time.monotonic() - started), 2)
    after = inspect_db_readonly(db_path, cfg)
    return _format_resume_result(
        run_summary, after, meta, mode_label, (elapsed, measure_db_files_bytes(db_path))
    )


def _check_resume_ssd(
    resolved: Path,
    settings_ro: MagallanSettings,
    deps: IndexingDependencies,
    target_mode: IndexingMode,
    meta: tuple[str, str, str],
) -> ResumeCommandOutcome | None:
    db_path = Path(meta[2])
    candidate_count, source_bytes, free_bytes = measure_sync_inputs(
        resolved, settings_ro, deps, ((), True), db_path
    )
    ssd_blocked = check_sync_ssd_budget(
        target_mode, (candidate_count, source_bytes), free_bytes, meta
    )
    if ssd_blocked is None:
        return None
    record_stopped_checkpoint(resolved, settings_ro, target_mode, ssd_blocked.message)
    return _stub_resume_outcome(
        ResumeCliStatus.FAILED, format_cli_mode_name(target_mode), meta, ssd_blocked.message
    )


def resume_workspace(options: ResumeCommandOptions) -> ResumeCommandOutcome:
    """Continue a paused, crashed, or stopped index job safely from its saved cursor."""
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
    target_mode, blocked = _check_resume_preconditions(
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
    ssd_err = _check_resume_ssd(resolved, settings_ro, deps, target_mode, meta)
    if ssd_err is not None:
        return ssd_err

    return _execute_resume(resolved, options, deps, target_mode, meta)


__all__ = ["ResumeCommandOptions", "resume_workspace"]
