"""Shared application orchestration for manual and automatic SQLite DB compaction."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem._editor_targets import validate_uninit_workspace
from magallan.adapters.storage import (
    WorkspaceJobLock,
    compact_sqlite_db,
    is_workspace_job_active,
    resolve_workspace_storage_settings,
    should_auto_compact_db,
)
from magallan.adapters.storage.sqlite_health import (
    inspect_db_readonly,
    resolve_settings_db_path,
)
from magallan.app.index_command import measure_db_files_bytes
from magallan.config import MagallanSettings
from magallan.domain.indexing import CompactCliStatus, CompactCommandOutcome
from magallan.errors import StorageError

_MIN_COMPACTION_SAVINGS_BYTES = 8192


@dataclass(frozen=True, slots=True)
class CompactCommandOptions:
    """Bundled inputs for compacting a workspace's SQLite index database."""

    workspace_root: Path
    use_local: bool = False
    data_dir_override: Path | None = None
    free_bytes_fn: Callable[[], int] | None = None
    home_dir: Path | None = None


def _stub_compact(
    status: CompactCliStatus,
    meta: tuple[str, str, str],
    message: str,
    *,
    before_bytes: int = 0,
) -> CompactCommandOutcome:
    return CompactCommandOutcome(
        status=status,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        before_bytes=before_bytes,
        after_bytes=before_bytes,
        message=message,
    )


def compact_workspace(options: CompactCommandOptions) -> CompactCommandOutcome:
    """Safely shrink SQLite WAL logs and free pages while preserving code index and vectors."""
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
        return _stub_compact(
            CompactCliStatus.CORRUPT_DB,
            meta,
            "Index DB is damaged. Run 'magallan restore' or 'magallan rebuild'.",
        )
    if not health.db_exists:
        return _stub_compact(
            CompactCliStatus.NOT_INDEXED,
            meta,
            "This workspace is not indexed yet. Run 'magallan index' first.",
        )
    active, pid = is_workspace_job_active(db_path)
    if active:
        pid_note = f" (PID {pid})" if pid is not None else ""
        return _stub_compact(
            CompactCliStatus.ALREADY_RUNNING,
            meta,
            f"Indexing is already running in this workspace{pid_note}. Wait or pause first.",
            before_bytes=measure_db_files_bytes(db_path),
        )
    started = time.monotonic()
    with WorkspaceJobLock(db_path) as acquired:
        if not acquired:
            return _stub_compact(
                CompactCliStatus.ALREADY_RUNNING,
                meta,
                "Indexing is already running in this workspace. Wait or pause first.",
                before_bytes=measure_db_files_bytes(db_path),
            )
        try:
            before_bytes, after_bytes = compact_sqlite_db(
                resolved,
                settings=settings_ro,
                free_bytes_fn=options.free_bytes_fn,
            )
        except StorageError as exc:
            return _stub_compact(
                CompactCliStatus.FAILED,
                meta,
                exc.message,
                before_bytes=measure_db_files_bytes(db_path),
            )
    elapsed = round(max(0.0, time.monotonic() - started), 2)
    reclaimed = max(0, before_bytes - after_bytes)
    is_same = reclaimed < _MIN_COMPACTION_SAVINGS_BYTES
    return CompactCommandOutcome(
        status=CompactCliStatus.ALREADY_COMPACT if is_same else CompactCliStatus.COMPACTED,
        workspace_root=meta[0],
        storage_mode=meta[1],
        db_path=meta[2],
        before_bytes=before_bytes,
        after_bytes=after_bytes,
        reclaimed_bytes=0 if is_same else reclaimed,
        elapsed_seconds=elapsed,
        message=(
            "Database is already compact."
            if is_same
            else f"Compacted database and reclaimed {reclaimed} bytes."
        ),
    )


def maybe_auto_compact_workspace(
    workspace_root: Path,
    settings: MagallanSettings,
    *,
    free_bytes_fn: Callable[[], int] | None = None,
) -> bool:
    """Silently compact in background after sync/watch when DB waste or WAL exceeds thresholds."""
    db_path = resolve_settings_db_path(workspace_root, settings)
    if not should_auto_compact_db(db_path, settings):
        return False
    with WorkspaceJobLock(db_path) as acquired:
        if not acquired:
            return False
        try:
            compact_sqlite_db(workspace_root, settings=settings, free_bytes_fn=free_bytes_fn)
            return True
        except StorageError:
            return False


__all__ = ["CompactCommandOptions", "compact_workspace", "maybe_auto_compact_workspace"]
