"""Internal loop, SSD-guard batch sync, and failure recovery helpers for magallan watch."""

import shutil
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.storage import SqliteCheckpointStore
from magallan.app._sync_helpers import check_sync_ssd_budget, record_stopped_checkpoint
from magallan.app.index_command import format_cli_mode_name, measure_db_files_bytes
from magallan.app.indexing_service import IndexingDependencies, IndexingService
from magallan.clock import utc_now
from magallan.config import MagallanSettings
from magallan.domain.indexing import (
    CheckpointStatus,
    IndexingMode,
    WatchBatchEvent,
    WatchCliStatus,
    complete_checkpoint,
)
from magallan.errors import StorageError


@dataclass
class WatchLoopState:
    """Mutable loop summary updated while watching workspace batches."""

    batches_synced: int = 0
    halt_status: WatchCliStatus | None = None
    stopped_reason: str = ""
    stopped_at: object = None


def clear_failure_checkpoint(resolved: Path, cfg: MagallanSettings) -> None:
    """Clear an earlier FAILED checkpoint once a live sync batch succeeds cleanly."""
    try:
        cp_store = SqliteCheckpointStore(resolved, settings=cfg)
        existing = cp_store.load_checkpoint()
        if existing is not None and existing.status == CheckpointStatus.FAILED:
            cp_store.save_checkpoint(complete_checkpoint(existing, updated_at=utc_now()))
    except (StorageError, OSError):
        return


def _handle_ssd_halt(
    ctx: tuple[Path, MagallanSettings, IndexingMode, tuple[str, str, str]],
    reason: str,
    state: WatchLoopState,
    on_event: Callable[[WatchBatchEvent], None] | None,
) -> None:
    resolved, cfg, target_mode, meta = ctx
    now = utc_now()
    full_reason = f"Watch stopped: {reason}"
    record_stopped_checkpoint(resolved, cfg, target_mode, full_reason)
    state.halt_status = WatchCliStatus.SSD_LOW
    state.stopped_reason = full_reason
    state.stopped_at = now
    if on_event is not None:
        on_event(
            WatchBatchEvent(
                status=WatchCliStatus.SSD_LOW,
                mode=format_cli_mode_name(target_mode),
                timestamp=now,
                db_size_bytes=measure_db_files_bytes(Path(meta[2])),
                message=full_reason,
            )
        )


def sync_watch_batch(
    ctx: tuple[Path, MagallanSettings, IndexingMode, tuple[str, str, str]],
    batch_paths: Sequence[str],
    runtime_pair: tuple[IndexingDependencies, IndexingService],
    state: WatchLoopState,
    on_event: Callable[[WatchBatchEvent], None] | None,
) -> None:
    """Validate SSD buffer for an incoming edit burst, sync batch, or halt cleanly."""
    resolved, cfg, target_mode, meta = ctx
    deps, svc = runtime_pair
    mode_label = format_cli_mode_name(target_mode)
    db_path = Path(meta[2])
    free_target = db_path.parent if db_path.parent.exists() else resolved
    free_bytes = (
        deps.free_bytes_fn()
        if deps.free_bytes_fn is not None
        else shutil.disk_usage(free_target).free
    )
    batch_bytes = sum(
        (resolved / rel).stat().st_size for rel in batch_paths if (resolved / rel).is_file()
    )
    ssd_err = check_sync_ssd_budget(target_mode, (len(batch_paths), batch_bytes), free_bytes, meta)
    if ssd_err is not None:
        _handle_ssd_halt(ctx, ssd_err.message, state, on_event)
        return
    started = time.monotonic()
    sync_outcome = svc.sync_paths(batch_paths, mode=target_mode)
    elapsed = round(max(0.0, time.monotonic() - started), 2)
    changed = sync_outcome.parsed_files + sync_outcome.deleted_files + sync_outcome.embedded_symbols
    if changed == 0 and not sync_outcome.diagnostics:
        return
    if not sync_outcome.diagnostics:
        clear_failure_checkpoint(resolved, cfg)
    state.batches_synced += 1
    msg = (
        sync_outcome.diagnostics[0]
        if sync_outcome.diagnostics
        else f"Synced {sync_outcome.added_files} added, {sync_outcome.updated_files} updated, "
        f"{sync_outcome.deleted_files} deleted"
    )
    if on_event is not None:
        on_event(
            WatchBatchEvent(
                status=WatchCliStatus.FAILED if sync_outcome.diagnostics else WatchCliStatus.SYNCED,
                mode=mode_label,
                timestamp=utc_now(),
                added_files=sync_outcome.added_files,
                updated_files=sync_outcome.updated_files,
                parsed_files=sync_outcome.parsed_files,
                deleted_files=sync_outcome.deleted_files,
                embedded_symbols=sync_outcome.embedded_symbols,
                db_size_bytes=measure_db_files_bytes(db_path),
                elapsed_seconds=elapsed,
                message=msg,
            )
        )
