"""Shared application orchestration for magallan pause across CLI and IDEs."""

from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem._editor_targets import validate_uninit_workspace
from magallan.adapters.storage import SqliteCheckpointStore, resolve_workspace_storage_settings
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.app.index_command import format_cli_mode_name, load_safe_checkpoint
from magallan.clock import utc_now
from magallan.domain.indexing import (
    CheckpointStatus,
    IndexingCheckpoint,
    PauseCliStatus,
    PauseCommandOutcome,
    format_checkpoint_stop_alert,
    pause_checkpoint,
)


@dataclass(frozen=True, slots=True)
class PauseCommandOptions:
    """Bundled inputs for pausing a running workspace index job."""

    workspace_root: Path
    use_local: bool = False
    data_dir_override: Path | None = None
    home_dir: Path | None = None


def _build_pause_outcome(
    status: PauseCliStatus,
    meta: tuple[str, str, str],
    message: str,
    *,
    checkpoint: IndexingCheckpoint | None = None,
) -> PauseCommandOutcome:
    return PauseCommandOutcome(
        status=status,
        mode=format_cli_mode_name(checkpoint.mode) if checkpoint is not None else "none",
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        phase=checkpoint.phase if checkpoint is not None else 0,
        progress_pct=checkpoint.progress_pct() if checkpoint is not None else 0.0,
        paused_at=checkpoint.updated_at if checkpoint is not None else None,
        message=message,
    )


def pause_workspace(options: PauseCommandOptions) -> PauseCommandOutcome:
    """Safely pause an active RUNNING index checkpoint without corrupting DB cursors."""
    resolved = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    settings_ro, record, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    meta = (record.workspace_root, record.storage_mode, db_path.as_posix())
    health = inspect_db_readonly(db_path, settings_ro)
    if health.db_exists and not health.is_healthy:
        return _build_pause_outcome(
            PauseCliStatus.CORRUPT_DB,
            meta,
            "Index DB is damaged. Run 'magallan restore' or 'magallan rebuild'.",
        )
    checkpoint = load_safe_checkpoint(resolved, settings_ro, health)
    if not health.db_exists and checkpoint is None:
        return _build_pause_outcome(
            PauseCliStatus.NOT_INDEXED,
            meta,
            "This workspace is not indexed yet — nothing is running to pause.",
        )
    if checkpoint is None or checkpoint.status in {
        CheckpointStatus.COMPLETED,
        CheckpointStatus.IDLE,
    }:
        return _build_pause_outcome(
            PauseCliStatus.NOTHING_RUNNING,
            meta,
            "Index is already complete — nothing is running to pause.",
            checkpoint=checkpoint,
        )
    if checkpoint.status == CheckpointStatus.FAILED:
        alert = format_checkpoint_stop_alert(checkpoint) or "Previous indexing job stopped."
        return _build_pause_outcome(
            PauseCliStatus.ALREADY_STOPPED,
            meta,
            alert,
            checkpoint=checkpoint,
        )
    if checkpoint.status == CheckpointStatus.PAUSED:
        return _build_pause_outcome(
            PauseCliStatus.ALREADY_PAUSED,
            meta,
            f"Already paused at phase {checkpoint.phase}/2 ({checkpoint.progress_pct():.1f}%). "
            "Run 'magallan resume' to continue.",
            checkpoint=checkpoint,
        )
    paused_cp = pause_checkpoint(checkpoint, updated_at=utc_now(), note="Paused by user")
    SqliteCheckpointStore(resolved, settings=settings_ro).save_checkpoint(paused_cp)
    return _build_pause_outcome(
        PauseCliStatus.PAUSED,
        meta,
        f"Paused {format_cli_mode_name(paused_cp.mode).title()} job at phase "
        f"{paused_cp.phase}/2 ({paused_cp.progress_pct():.1f}%). "
        "Run 'magallan resume' later to continue.",
        checkpoint=paused_cp,
    )


__all__ = ["PauseCommandOptions", "pause_workspace"]
