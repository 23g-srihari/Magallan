"""Read-only application orchestration for magallan status and --live polling."""

from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem._editor_targets import validate_uninit_workspace
from magallan.adapters.storage import (
    is_workspace_job_active,
    resolve_backup_path,
    resolve_workspace_storage_settings,
    verify_backup_snapshot,
)
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.app.index_command import (
    format_cli_mode_name,
    load_safe_checkpoint,
    measure_db_files_bytes,
)
from magallan.domain.contracts import IndexHealth
from magallan.domain.indexing import (
    CheckpointStatus,
    IndexingCheckpoint,
    StatusCliState,
    StatusCommandOutcome,
    format_checkpoint_stop_alert,
)


@dataclass(frozen=True, slots=True)
class StatusCommandOptions:
    """Bundled inputs for inspecting a workspace's index health and checkpoint state."""

    workspace_root: Path
    use_local: bool = False
    data_dir_override: Path | None = None
    home_dir: Path | None = None


def _compute_ai_ready_pct(health: IndexHealth, mode_label: str) -> float:
    if mode_label != "smart":
        return 0.0
    if health.total_symbols <= 0:
        return 100.0 if health.total_files > 0 else 0.0
    return min(100.0, round((health.embedded_symbols / health.total_symbols) * 100.0, 1))


def _resolve_mode_label(health: IndexHealth, checkpoint: IndexingCheckpoint | None) -> str:
    if checkpoint is not None:
        return format_cli_mode_name(checkpoint.mode)
    if health.embedded_symbols > 0:
        return "smart"
    if health.db_exists:
        return "fast"
    return "none"


def _classify_healthy_db(
    checkpoint: IndexingCheckpoint | None,
    active_job: bool,
    active_pid: int | None,
) -> tuple[StatusCliState, str, str, str]:
    if active_job:
        pid_note = f" (PID {active_pid})" if active_pid is not None else ""
        return StatusCliState.RUNNING, "", "", f"Indexing in progress{pid_note}."
    if checkpoint is None:
        return StatusCliState.HEALTHY, "", "", "Index is healthy and ready."
    timestamp = checkpoint.updated_at.strftime("%Y-%m-%d %H:%M:%S UTC")
    if checkpoint.status == CheckpointStatus.PAUSED:
        reason = checkpoint.note or "Paused by user."
        return (
            StatusCliState.PAUSED,
            timestamp,
            reason,
            f"Paused at {timestamp}: {reason} Run 'magallan resume'.",
        )
    if checkpoint.status == CheckpointStatus.FAILED:
        alert = format_checkpoint_stop_alert(checkpoint) or checkpoint.note or "Indexing stopped."
        return (
            StatusCliState.FAILED,
            timestamp,
            checkpoint.note or alert,
            f"Stopped at {timestamp}: {checkpoint.note or alert} Run 'magallan resume'.",
        )
    if checkpoint.status == CheckpointStatus.RUNNING:
        return (
            StatusCliState.INTERRUPTED,
            timestamp,
            "Previous indexing process exited before completion.",
            f"Interrupted (last update {timestamp}). Run 'magallan resume'.",
        )
    return StatusCliState.HEALTHY, "", "", "Index is healthy and ready."


def get_workspace_status(options: StatusCommandOptions) -> StatusCommandOutcome:
    """Inspect DB health, checkpoint, lock, and backup status without mutating disk."""
    resolved = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    settings_ro, record, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    bak_path = resolve_backup_path(resolved, settings_ro)
    has_bak = bak_path.is_file()
    bak_valid = verify_backup_snapshot(resolved, settings=settings_ro) if has_bak else False
    health = inspect_db_readonly(db_path, settings_ro)
    db_bytes = measure_db_files_bytes(db_path)

    if not health.db_exists:
        bak_note = " A .bak snapshot exists — run 'magallan restore'." if bak_valid else ""
        return StatusCommandOutcome(
            state=StatusCliState.NOT_INDEXED,
            workspace_root=record.workspace_root,
            storage_mode=record.storage_mode,
            db_path=db_path.as_posix(),
            has_backup=has_bak,
            backup_valid=bak_valid,
            message=f"Not indexed yet — run 'magallan index' first.{bak_note}",
        )
    if not health.is_healthy:
        recovery_cmd = "magallan restore" if bak_valid else "magallan rebuild"
        reason_text = health.status_reason.value if health.status_reason is not None else "unknown"
        return StatusCommandOutcome(
            state=StatusCliState.CORRUPT_DB,
            workspace_root=record.workspace_root,
            storage_mode=record.storage_mode,
            db_path=db_path.as_posix(),
            db_size_bytes=db_bytes,
            has_backup=has_bak,
            backup_valid=bak_valid,
            message=f"Index DB is damaged ({reason_text}). Run '{recovery_cmd}'.",
        )
    active_job, active_pid = is_workspace_job_active(db_path)
    checkpoint = load_safe_checkpoint(resolved, settings_ro, health)
    mode_label = _resolve_mode_label(health, checkpoint)
    state, stopped_at, stop_reason, message = _classify_healthy_db(
        checkpoint, active_job, active_pid
    )
    total_files = checkpoint.total_files if checkpoint is not None else health.total_files
    progress_pct = (
        checkpoint.progress_pct()
        if checkpoint is not None
        else (100.0 if health.total_files > 0 else 0.0)
    )
    last_synced = (
        health.last_synced_at.strftime("%Y-%m-%d %H:%M:%S UTC")
        if health.last_synced_at is not None
        else ""
    )
    return StatusCommandOutcome(
        state=state,
        workspace_root=record.workspace_root,
        storage_mode=record.storage_mode,
        db_path=db_path.as_posix(),
        mode=mode_label,
        indexed_files=health.total_files,
        total_files=total_files,
        progress_pct=progress_pct,
        ai_ready_pct=_compute_ai_ready_pct(health, mode_label),
        db_size_bytes=db_bytes,
        has_backup=has_bak,
        backup_valid=bak_valid,
        active_pid=active_pid,
        last_synced_at=last_synced,
        stopped_at=stopped_at,
        stop_reason=stop_reason,
        message=message,
    )


__all__ = ["StatusCommandOptions", "get_workspace_status"]
