"""Application orchestration for creating and deleting verified SQLite .bak snapshots."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem._editor_targets import validate_uninit_workspace
from magallan.adapters.storage import (
    WorkspaceJobLock,
    create_db_backup,
    is_workspace_job_active,
    resolve_backup_path,
    resolve_workspace_storage_settings,
)
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.domain.indexing import BackupCliStatus, BackupCommandOutcome
from magallan.errors import StorageError


@dataclass(frozen=True, slots=True)
class BackupCommandOptions:
    """Bundled inputs for creating or deleting a workspace .bak index snapshot."""

    workspace_root: Path
    use_local: bool = False
    data_dir_override: Path | None = None
    free_bytes_fn: Callable[[], int] | None = None
    home_dir: Path | None = None


def _stub_backup(
    status: BackupCliStatus,
    meta: tuple[str, str, str],
    message: str,
    *,
    backup_path: str = "",
) -> BackupCommandOutcome:
    return BackupCommandOutcome(
        status=status,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        backup_path=backup_path,
        message=message,
    )


def _measure_backup_artifacts(bak_path: Path) -> tuple[bool, int]:
    tmp_bak = bak_path.with_name(f"{bak_path.name}.tmp")
    total_bytes = sum(path.stat().st_size for path in (bak_path, tmp_bak) if path.is_file())
    return bak_path.is_file() or tmp_bak.is_file(), total_bytes


def inspect_backup_target(options: BackupCommandOptions) -> tuple[bool, int, bool, str]:
    """Inspect .bak existence, byte size, and DB health without mutating disk state."""
    resolved = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    settings_ro, _, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    bak_path = resolve_backup_path(resolved, settings_ro)
    exists, size_bytes = _measure_backup_artifacts(bak_path)
    health = inspect_db_readonly(db_path, settings_ro)
    db_missing_or_damaged = not health.db_exists or not health.is_healthy
    return exists, size_bytes, db_missing_or_damaged, bak_path.as_posix()


def backup_workspace(options: BackupCommandOptions) -> BackupCommandOutcome:
    """Create a verified online .bak snapshot while guarding corrupt DBs, locks, and low SSD."""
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
        return _stub_backup(
            BackupCliStatus.CORRUPT_DB,
            meta,
            "Index DB is damaged. Run 'magallan restore' or 'magallan rebuild'.",
        )
    if not health.db_exists:
        return _stub_backup(
            BackupCliStatus.NOT_INDEXED,
            meta,
            "This workspace is not indexed yet. Run 'magallan index' first.",
        )
    active, pid = is_workspace_job_active(db_path)
    if active:
        pid_note = f" (PID {pid})" if pid is not None else ""
        return _stub_backup(
            BackupCliStatus.ALREADY_RUNNING,
            meta,
            f"Indexing is already running in this workspace{pid_note}. Wait or pause first.",
        )
    started = time.monotonic()
    with WorkspaceJobLock(db_path) as acquired:
        if not acquired:
            return _stub_backup(
                BackupCliStatus.ALREADY_RUNNING,
                meta,
                "Indexing is already running in this workspace. Wait or pause first.",
            )
        target_bak = resolve_backup_path(resolved, settings_ro)
        had_existing = target_bak.is_file()
        try:
            bak_path = create_db_backup(
                resolved,
                settings=settings_ro,
                free_bytes_fn=options.free_bytes_fn,
            )
        except StorageError as exc:
            return _stub_backup(
                BackupCliStatus.FAILED,
                meta,
                exc.message,
                backup_path=target_bak.as_posix() if had_existing else "",
            )
    elapsed = round(max(0.0, time.monotonic() - started), 2)
    bak_bytes = bak_path.stat().st_size if bak_path.is_file() else 0
    return BackupCommandOutcome(
        status=BackupCliStatus.BACKED_UP,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        backup_path=bak_path.as_posix(),
        backup_bytes=bak_bytes,
        replaced_existing=had_existing,
        elapsed_seconds=elapsed,
        message=f"Saved verified backup snapshot at {bak_path.as_posix()}.",
    )


def delete_workspace_backup(options: BackupCommandOptions) -> BackupCommandOutcome:
    """Safely delete an existing .bak snapshot while leaving index.db untouched."""
    resolved = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    settings_ro, record, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    meta = (record.workspace_root, record.storage_mode, db_path.as_posix())
    bak_path = resolve_backup_path(resolved, settings_ro)
    exists, total_bytes = _measure_backup_artifacts(bak_path)
    if not exists:
        return _stub_backup(BackupCliStatus.NO_BACKUP, meta, "No backup snapshot found.")
    active, pid = is_workspace_job_active(db_path)
    if active:
        pid_note = f" (PID {pid})" if pid is not None else ""
        return _stub_backup(
            BackupCliStatus.ALREADY_RUNNING,
            meta,
            f"Indexing is already running in this workspace{pid_note}. Wait or pause first.",
            backup_path=bak_path.as_posix(),
        )
    started = time.monotonic()
    with WorkspaceJobLock(db_path) as acquired:
        if not acquired:
            return _stub_backup(
                BackupCliStatus.ALREADY_RUNNING,
                meta,
                "Indexing is already running in this workspace. Wait or pause first.",
                backup_path=bak_path.as_posix(),
            )
        tmp_bak = bak_path.with_name(f"{bak_path.name}.tmp")
        for artifact in (bak_path, tmp_bak):
            if artifact.is_file():
                artifact.unlink()
    elapsed = round(max(0.0, time.monotonic() - started), 2)
    return BackupCommandOutcome(
        status=BackupCliStatus.DELETED,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        backup_path=bak_path.as_posix(),
        backup_bytes=total_bytes,
        replaced_existing=True,
        elapsed_seconds=elapsed,
        message=f"Deleted backup snapshot at {bak_path.as_posix()}.",
    )


__all__ = [
    "BackupCommandOptions",
    "backup_workspace",
    "delete_workspace_backup",
    "inspect_backup_target",
]
