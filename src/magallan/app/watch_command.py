"""Live watch orchestration with startup catch-up, low-SSD hard stop, and Ctrl+C flush."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem import DebouncedWorkspaceWatcher
from magallan.adapters.filesystem._editor_targets import validate_uninit_workspace
from magallan.adapters.storage import resolve_workspace_storage_settings
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.app._sync_helpers import check_sync_preconditions, record_stopped_checkpoint
from magallan.app._watch_helpers import WatchLoopState, sync_watch_batch
from magallan.app.compact_command import maybe_auto_compact_workspace
from magallan.app.index_command import (
    format_cli_mode_name,
    load_safe_checkpoint,
    measure_db_files_bytes,
    normalize_cli_mode,
)
from magallan.app.indexing_service import IndexingDependencies, IndexingService
from magallan.app.sync_command import SyncCommandOptions, sync_workspace
from magallan.clock import utc_now
from magallan.config import MagallanSettings
from magallan.domain.indexing import (
    IndexingMode,
    SyncCliStatus,
    WatchBatchEvent,
    WatchCliStatus,
    WatchCommandOutcome,
)
from magallan.errors import ConfigurationError

DEFAULT_CLI_WATCH_POLL_MS = 400
_MIN_DEBOUNCE_MS = 10
_SYNC_TO_WATCH_STATUS: dict[SyncCliStatus, WatchCliStatus] = {
    SyncCliStatus.NOT_INDEXED: WatchCliStatus.NOT_INDEXED,
    SyncCliStatus.PAUSED_EXISTS: WatchCliStatus.PAUSED_EXISTS,
    SyncCliStatus.CORRUPT_DB: WatchCliStatus.CORRUPT_DB,
    SyncCliStatus.MODE_LOCKED: WatchCliStatus.MODE_LOCKED,
    SyncCliStatus.PAUSED: WatchCliStatus.STOPPED,
    SyncCliStatus.FAILED: WatchCliStatus.FAILED,
}


@dataclass(frozen=True, slots=True)
class WatchCommandOptions:
    """Bundled options for running magallan watch cleanly."""

    workspace_root: Path
    requested_mode: str | None = None
    use_local: bool = False
    debounce_ms: int | None = None
    poll_interval_ms: int = DEFAULT_CLI_WATCH_POLL_MS
    prefer_watchfiles: bool = True
    data_dir_override: Path | None = None
    deps_factory: Callable[[Path], IndexingDependencies] | None = None
    stop_requested: Callable[[], bool] | None = None
    on_event: Callable[[WatchBatchEvent], None] | None = None
    home_dir: Path | None = None


def _map_precondition_failure(
    sync_status: SyncCliStatus,
    mode: str,
    meta: tuple[str, str, str],
    message: str,
) -> WatchCommandOutcome:
    mapped = _SYNC_TO_WATCH_STATUS.get(sync_status, WatchCliStatus.FAILED)
    if "insufficient free ssd space" in message.lower():
        mapped = WatchCliStatus.SSD_LOW
    is_error_halt = mapped in {WatchCliStatus.SSD_LOW, WatchCliStatus.FAILED}
    return WatchCommandOutcome(
        status=mapped,
        mode=mode,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        stopped_reason=message if is_error_halt else "",
        stopped_at=utc_now() if is_error_halt else None,
        message=message,
    )


def _startup_catchup(
    resolved: Path,
    options: WatchCommandOptions,
    mode_label: str,
    meta: tuple[str, str, str],
) -> WatchCommandOutcome | None:
    startup = sync_workspace(
        SyncCommandOptions(
            workspace_root=resolved,
            requested_mode=options.requested_mode,
            use_local=options.use_local,
            data_dir_override=options.data_dir_override,
            deps_factory=options.deps_factory,
            pause_requested=options.stop_requested,
            home_dir=options.home_dir,
        )
    )
    if startup.status in _SYNC_TO_WATCH_STATUS:
        return _map_precondition_failure(startup.status, startup.mode, meta, startup.message)
    if options.on_event is not None and startup.status == SyncCliStatus.SYNCED:
        options.on_event(
            WatchBatchEvent(
                status=WatchCliStatus.SYNCED,
                mode=mode_label,
                timestamp=utc_now(),
                parsed_files=startup.parsed_files,
                deleted_files=startup.deleted_files,
                embedded_symbols=startup.embedded_symbols,
                db_size_bytes=startup.db_size_bytes,
                elapsed_seconds=startup.elapsed_seconds,
                message=startup.message,
            )
        )
    if options.on_event is not None:
        options.on_event(
            WatchBatchEvent(
                status=WatchCliStatus.UP_TO_DATE,
                mode=mode_label,
                timestamp=utc_now(),
                db_size_bytes=startup.db_size_bytes,
                message=f"Watching {resolved.name} ({mode_label.title()} mode) — Ctrl+C to stop.",
            )
        )
    return None


def _run_watch_loop(
    resolved: Path,
    options: WatchCommandOptions,
    cfg: MagallanSettings,
    target_mode: IndexingMode,
    meta: tuple[str, str, str],
) -> WatchLoopState:
    state = WatchLoopState()
    mode_label = format_cli_mode_name(target_mode)
    deps = options.deps_factory(resolved) if options.deps_factory else IndexingDependencies()
    watcher = deps.watcher or DebouncedWorkspaceWatcher(
        resolved,
        settings=cfg,
        poll_interval_ms=options.poll_interval_ms,
        prefer_watchfiles=options.prefer_watchfiles,
    )
    scoped_deps = IndexingDependencies(
        scanner=deps.scanner,
        parser=deps.parser,
        store=deps.store,
        embedding_queue=deps.embedding_queue,
        checkpoint_store=deps.checkpoint_store,
        vector_index=deps.vector_index,
        embedder_factory=deps.embedder_factory,
        free_bytes_fn=deps.free_bytes_fn,
        watcher=watcher,
        workers=deps.workers,
        phase1_batch_size=deps.phase1_batch_size,
        gpu_probe_fn=deps.gpu_probe_fn,
    )

    def _should_stop() -> bool:
        if state.halt_status is not None:
            return True
        if not resolved.exists() or not resolved.is_dir():
            now = utc_now()
            msg = "Workspace directory no longer exists — watch stopped."
            record_stopped_checkpoint(resolved, cfg, target_mode, msg)
            state.halt_status = WatchCliStatus.WORKSPACE_MISSING
            state.stopped_reason = msg
            state.stopped_at = now
            if options.on_event is not None:
                options.on_event(
                    WatchBatchEvent(
                        status=WatchCliStatus.WORKSPACE_MISSING,
                        mode=mode_label,
                        timestamp=now,
                        message=msg,
                    )
                )
            return True
        return bool(options.stop_requested is not None and options.stop_requested())

    ctx_tuple = (resolved, cfg, target_mode, meta)
    with IndexingService(resolved, settings=cfg, deps=scoped_deps) as svc:
        watcher.watch(
            lambda paths: (
                None
                if state.halt_status is not None or not paths
                else sync_watch_batch(ctx_tuple, paths, (deps, svc), state, options.on_event)
            ),
            stop_requested=_should_stop,
            debounce_ms=options.debounce_ms,
        )
    return state


def watch_workspace(options: WatchCommandOptions) -> WatchCommandOutcome:
    """Catch up unsynced changes, then keep the index updated live until stopped."""
    resolved = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    if options.requested_mode is not None:
        normalize_cli_mode(options.requested_mode)
    if options.debounce_ms is not None and options.debounce_ms < _MIN_DEBOUNCE_MS:
        raise ConfigurationError(
            f"--debounce-ms must be >= {_MIN_DEBOUNCE_MS}.", code="invalid_debounce"
        )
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
        return _map_precondition_failure(blocked.status, blocked.mode, meta, blocked.message)

    mode_label = format_cli_mode_name(target_mode)
    startup_err = _startup_catchup(resolved, options, mode_label, meta)
    if startup_err is not None:
        return startup_err

    cfg, _, live_db = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=True,
    )
    state = _run_watch_loop(resolved, options, cfg, target_mode, meta)
    if state.halt_status is None and state.batches_synced > 0:
        maybe_auto_compact_workspace(resolved, cfg)
    after = inspect_db_readonly(live_db, cfg)
    db_bytes = measure_db_files_bytes(live_db)
    if state.halt_status is not None:
        return WatchCommandOutcome(
            status=state.halt_status,
            mode=mode_label,
            workspace_root=meta[0],
            storage_mode=meta[1],
            db_path=meta[2],
            batches_synced=state.batches_synced,
            total_files=after.total_files,
            stopped_reason=state.stopped_reason,
            stopped_at=state.stopped_at if isinstance(state.stopped_at, type(utc_now())) else None,
            db_size_bytes=db_bytes,
            message=state.stopped_reason,
        )
    return WatchCommandOutcome(
        status=WatchCliStatus.STOPPED,
        mode=mode_label,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        batches_synced=state.batches_synced,
        total_files=after.total_files,
        db_size_bytes=db_bytes,
        message=f"Stopped watch cleanly after {state.batches_synced} live sync(s).",
    )


__all__ = ["DEFAULT_CLI_WATCH_POLL_MS", "WatchCommandOptions", "watch_workspace"]
