"""Application orchestration for non-destructive SQLite repair and .bak restore."""

import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem._editor_targets import validate_uninit_workspace
from magallan.adapters.storage import (
    WorkspaceJobLock,
    is_workspace_job_active,
    recover_db_safely,
    resolve_backup_path,
    resolve_workspace_storage_settings,
    restore_db_from_backup,
    verify_backup_snapshot,
)
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.adapters.storage.sqlite_recovery import BACKUP_SSD_BUFFER_BYTES
from magallan.app.index_command import measure_db_files_bytes
from magallan.config import MagallanSettings
from magallan.domain.indexing import (
    RecoveryMethod,
    RestoreCliStatus,
    RestoreCommandOutcome,
    check_ssd_free_space,
)
from magallan.errors import StorageError


@dataclass(frozen=True, slots=True)
class RestoreCommandOptions:
    """Bundled inputs for repairing a damaged index or restoring from .bak."""

    workspace_root: Path
    use_local: bool = False
    from_backup: bool = False
    data_dir_override: Path | None = None
    free_bytes_fn: Callable[[], int] | None = None
    home_dir: Path | None = None


def _stub_restore(
    status: RestoreCliStatus,
    meta: tuple[str, str, str],
    message: str,
    *,
    backup_path: str = "",
) -> RestoreCommandOutcome:
    return RestoreCommandOutcome(
        status=status,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        backup_path=backup_path,
        message=message,
    )


def needs_from_backup_confirm(options: RestoreCommandOptions) -> bool:
    """Return True when --from-backup would replace an already healthy index.db."""
    if not options.from_backup:
        return False
    resolved = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    settings_ro, _, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    if not verify_backup_snapshot(resolved, settings=settings_ro):
        return False
    return inspect_db_readonly(db_path, settings_ro).is_healthy


def _restore_explicit_backup(
    resolved: Path,
    settings_ro: MagallanSettings,
    db_path: Path,
    bak_path: Path,
    free_bytes_fn: Callable[[], int] | None,
) -> tuple[RestoreCliStatus, str]:
    if not verify_backup_snapshot(resolved, settings=settings_ro):
        return (
            RestoreCliStatus.NEEDS_REBUILD,
            "No valid .bak backup snapshot found. Run 'magallan rebuild' instead.",
        )
    free_bytes = (
        free_bytes_fn() if free_bytes_fn is not None else shutil.disk_usage(db_path.parent).free
    )
    ssd = check_ssd_free_space(
        free_bytes, bak_path.stat().st_size, buffer_bytes=BACKUP_SSD_BUFFER_BYTES
    )
    if not ssd.allowed:
        return RestoreCliStatus.FAILED, ssd.reason
    if not restore_db_from_backup(resolved, settings=settings_ro):
        return RestoreCliStatus.FAILED, "Failed to restore database from .bak snapshot."
    if not inspect_db_readonly(db_path, settings_ro).is_healthy:
        return (
            RestoreCliStatus.FAILED,
            "Restored snapshot failed health validation. Run 'magallan rebuild'.",
        )
    return (
        RestoreCliStatus.RESTORED_BACKUP,
        "Restored index database from verified .bak snapshot.",
    )


def _status_for_recovery(method: RecoveryMethod) -> RestoreCliStatus:
    mapping = {
        RecoveryMethod.HEALTHY: RestoreCliStatus.HEALTHY,
        RecoveryMethod.REPAIRED_IN_PLACE: RestoreCliStatus.REPAIRED_IN_PLACE,
        RecoveryMethod.RESTORED_BACKUP: RestoreCliStatus.RESTORED_BACKUP,
    }
    return mapping.get(method, RestoreCliStatus.NEEDS_REBUILD)


def _execute_restore_locked(
    resolved: Path,
    settings_ro: MagallanSettings,
    db_path: Path,
    bak_path: Path,
    options: RestoreCommandOptions,
) -> tuple[RestoreCliStatus, str]:
    if options.from_backup:
        return _restore_explicit_backup(
            resolved, settings_ro, db_path, bak_path, options.free_bytes_fn
        )
    try:
        recovery = recover_db_safely(
            resolved, settings=settings_ro, free_bytes_fn=options.free_bytes_fn
        )
    except StorageError as exc:
        return RestoreCliStatus.FAILED, exc.message
    if recovery is None:
        return (
            RestoreCliStatus.NEEDS_REBUILD,
            "Index DB could not be repaired and no valid .bak was found. Run 'magallan rebuild'.",
        )
    return _status_for_recovery(recovery.method), recovery.detail


def restore_workspace(options: RestoreCommandOptions) -> RestoreCommandOutcome:
    """Repair a damaged index non-destructively or restore from a verified .bak snapshot."""
    resolved = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    settings_ro, record, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    meta = (record.workspace_root, record.storage_mode, db_path.as_posix())
    bak_path = resolve_backup_path(resolved, settings_ro)
    bak_str = bak_path.as_posix() if bak_path.is_file() else ""
    health = inspect_db_readonly(db_path, settings_ro)
    if not health.db_exists and not bak_path.is_file():
        return _stub_restore(
            RestoreCliStatus.NOT_INDEXED,
            meta,
            "This workspace is not indexed yet and has no .bak backup. Run 'magallan index' first.",
        )
    active, pid = is_workspace_job_active(db_path)
    if active:
        pid_note = f" (PID {pid})" if pid is not None else ""
        return _stub_restore(
            RestoreCliStatus.ALREADY_RUNNING,
            meta,
            f"Indexing is already running in this workspace{pid_note}. Wait or pause first.",
            backup_path=bak_str,
        )
    started = time.monotonic()
    with WorkspaceJobLock(db_path) as acquired:
        if not acquired:
            return _stub_restore(
                RestoreCliStatus.ALREADY_RUNNING,
                meta,
                "Indexing is already running in this workspace. Wait or pause first.",
                backup_path=bak_str,
            )
        cli_status, detail = _execute_restore_locked(
            resolved, settings_ro, db_path, bak_path, options
        )
    if cli_status in {RestoreCliStatus.NEEDS_REBUILD, RestoreCliStatus.FAILED}:
        return _stub_restore(cli_status, meta, detail, backup_path=bak_str)
    return RestoreCommandOutcome(
        status=cli_status,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        backup_path=bak_str,
        preserved_vectors=True,
        db_size_bytes=measure_db_files_bytes(db_path),
        elapsed_seconds=round(max(0.0, time.monotonic() - started), 2),
        message=detail,
    )


__all__ = ["RestoreCommandOptions", "needs_from_backup_confirm", "restore_workspace"]
