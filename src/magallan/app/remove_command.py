"""Application orchestration for deleting single-repo or all workspace indexes."""

import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem._editor_targets import validate_uninit_workspace
from magallan.adapters.storage import (
    WorkspaceJobLock,
    is_workspace_job_active,
    list_stored_workspaces,
    resolve_global_indexes_root,
    resolve_workspace_storage_settings,
)
from magallan.adapters.storage.job_lock import JOB_LOCK_FILENAME
from magallan.adapters.storage.sqlite_health import WAL_SUFFIXES
from magallan.domain.indexing import RemoveCliStatus, RemoveCommandOutcome


@dataclass(frozen=True, slots=True)
class RemoveCommandOptions:
    """Bundled inputs for deleting a single repo index or all AppData workspace indexes."""

    workspace_root: Path | None = None
    use_local: bool = False
    remove_all: bool = False
    keep_backup: bool = False
    data_dir_override: Path | None = None
    home_dir: Path | None = None


def _measure_dir_bytes(target_dir: Path) -> int:
    if not target_dir.is_dir():
        return 0
    return sum(path.stat().st_size for path in target_dir.rglob("*") if path.is_file())


def _db_artifact_paths(db_path: Path, *, keep_backup: bool) -> list[Path]:
    suffixes = ["", *WAL_SUFFIXES, ".restore_tmp", ".bak.tmp"]
    if not keep_backup:
        suffixes.append(".bak")
    candidates = [Path(f"{db_path}{suffix}") for suffix in suffixes]
    return [path for path in candidates if path.is_file()]


def _delete_db_artifacts(
    db_path: Path, storage_dir: Path, *, keep_backup: bool, include_meta: bool = True
) -> int:
    freed = 0
    for artifact in _db_artifact_paths(db_path, keep_backup=keep_backup):
        freed += artifact.stat().st_size
        artifact.unlink()
    if include_meta and not keep_backup and storage_dir.is_dir():
        for extra in storage_dir.rglob("*"):
            if extra.is_file() and extra.name != JOB_LOCK_FILENAME:
                freed += extra.stat().st_size
                extra.unlink()
    return freed


def _finalize_empty_storage_dir(db_path: Path, storage_dir: Path, *, keep_backup: bool) -> None:
    lock_file = db_path.parent / JOB_LOCK_FILENAME
    if lock_file.is_file():
        lock_file.unlink()
    if not keep_backup and storage_dir.is_dir():
        shutil.rmtree(storage_dir, ignore_errors=True)
    elif storage_dir.is_dir() and not any(storage_dir.iterdir()):
        storage_dir.rmdir()


def inspect_remove_target(options: RemoveCommandOptions) -> tuple[bool, int, int, str]:
    """Inspect whether targets exist, their count, total bytes, and a human label."""
    if options.remove_all:
        entries = list_stored_workspaces(data_dir_override=options.data_dir_override)
        total_bytes = sum(entry.size_bytes for entry in entries)
        return len(entries) > 0, len(entries), total_bytes, f"all {len(entries)} workspaces"
    root_arg = options.workspace_root if options.workspace_root is not None else Path(".")
    resolved = validate_uninit_workspace(root_arg, home_dir=options.home_dir)
    _, record, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    storage_dir = db_path.parent
    if options.use_local or options.keep_backup:
        files = _db_artifact_paths(db_path, keep_backup=options.keep_backup)
        total_bytes = sum(path.stat().st_size for path in files)
        return len(files) > 0, 1 if files else 0, total_bytes, record.workspace_root
    if not storage_dir.is_dir():
        return False, 0, 0, record.workspace_root
    total_bytes = _measure_dir_bytes(storage_dir)
    return total_bytes > 0 or any(storage_dir.iterdir()), 1, total_bytes, record.workspace_root


def _remove_all_workspaces(options: RemoveCommandOptions) -> RemoveCommandOutcome:
    started = time.monotonic()
    entries = list_stored_workspaces(data_dir_override=options.data_dir_override)
    if not entries:
        return RemoveCommandOutcome(
            status=RemoveCliStatus.NOT_INDEXED,
            scope="all",
            storage_mode="global",
            kept_backup=options.keep_backup,
            message="No indexed workspaces found.",
        )
    indexes_root = resolve_global_indexes_root(data_dir_override=options.data_dir_override)
    for entry in entries:
        entry_dir = indexes_root / entry.folder_key
        entry_db = entry_dir / "index.db"
        active, pid = is_workspace_job_active(entry_db)
        if active:
            pid_note = f" (PID {pid})" if pid is not None else ""
            return RemoveCommandOutcome(
                status=RemoveCliStatus.ALREADY_RUNNING,
                scope="all",
                workspace_root=entry.workspace_root,
                storage_mode="global",
                kept_backup=options.keep_backup,
                message=(
                    f"Indexing is running in {entry.workspace_root}{pid_note}. "
                    "Wait or pause before removing."
                ),
            )
    freed_total = 0
    removed = 0
    for entry in entries:
        entry_dir = indexes_root / entry.folder_key
        entry_db = entry_dir / "index.db"
        with WorkspaceJobLock(entry_db) as acquired:
            if not acquired:
                return RemoveCommandOutcome(
                    status=RemoveCliStatus.ALREADY_RUNNING,
                    scope="all",
                    workspace_root=entry.workspace_root,
                    storage_mode="global",
                    removed_count=removed,
                    freed_bytes=freed_total,
                    kept_backup=options.keep_backup,
                    message=f"Indexing is running in {entry.workspace_root}. Wait or pause first.",
                )
            freed_total += _delete_db_artifacts(
                entry_db, entry_dir, keep_backup=options.keep_backup
            )
            removed += 1
        _finalize_empty_storage_dir(entry_db, entry_dir, keep_backup=options.keep_backup)
    return RemoveCommandOutcome(
        status=RemoveCliStatus.REMOVED,
        scope="all",
        storage_mode="global",
        removed_count=removed,
        freed_bytes=freed_total,
        kept_backup=options.keep_backup,
        elapsed_seconds=round(max(0.0, time.monotonic() - started), 2),
        message=f"Removed {removed} stored workspace index(es).",
    )


def remove_workspace_indexes(options: RemoveCommandOptions) -> RemoveCommandOutcome:
    """Delete the stored index for one workspace or all AppData workspaces safely."""
    if options.remove_all:
        return _remove_all_workspaces(options)
    root_arg = options.workspace_root if options.workspace_root is not None else Path(".")
    resolved = validate_uninit_workspace(root_arg, home_dir=options.home_dir)
    _, record, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    has_targets, _, _, _ = inspect_remove_target(options)
    if not has_targets:
        return RemoveCommandOutcome(
            status=RemoveCliStatus.NOT_INDEXED,
            scope="repo",
            workspace_root=record.workspace_root,
            storage_mode=record.storage_mode,
            kept_backup=options.keep_backup,
            message="This workspace is not indexed yet.",
        )
    active, pid = is_workspace_job_active(db_path)
    if active:
        pid_note = f" (PID {pid})" if pid is not None else ""
        return RemoveCommandOutcome(
            status=RemoveCliStatus.ALREADY_RUNNING,
            scope="repo",
            workspace_root=record.workspace_root,
            storage_mode=record.storage_mode,
            kept_backup=options.keep_backup,
            message=(
                f"Indexing is already running in this workspace{pid_note}. Wait or pause first."
            ),
        )
    started = time.monotonic()
    with WorkspaceJobLock(db_path) as acquired:
        if not acquired:
            return RemoveCommandOutcome(
                status=RemoveCliStatus.ALREADY_RUNNING,
                scope="repo",
                workspace_root=record.workspace_root,
                storage_mode=record.storage_mode,
                kept_backup=options.keep_backup,
                message="Indexing is already running in this workspace. Wait or pause first.",
            )
        freed = _delete_db_artifacts(
            db_path,
            db_path.parent,
            keep_backup=options.keep_backup,
            include_meta=not options.use_local,
        )
    _finalize_empty_storage_dir(db_path, db_path.parent, keep_backup=options.keep_backup)
    return RemoveCommandOutcome(
        status=RemoveCliStatus.REMOVED,
        scope="repo",
        workspace_root=record.workspace_root,
        storage_mode=record.storage_mode,
        removed_count=1,
        freed_bytes=freed,
        kept_backup=options.keep_backup,
        elapsed_seconds=round(max(0.0, time.monotonic() - started), 2),
        message=(
            "Removed index while keeping .bak snapshot."
            if options.keep_backup
            else "Removed stored index."
        ),
    )


__all__ = ["RemoveCommandOptions", "inspect_remove_target", "remove_workspace_indexes"]
