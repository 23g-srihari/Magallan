"""Non-destructive SQLite WAL/FTS5 repair, online backup, and .bak recovery."""

import os
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from pathlib import Path

from magallan.adapters.storage.schema import (
    SCHEMA_FTS_STATEMENTS,
    SCHEMA_INDEX_STATEMENTS,
    apply_connection_pragmas,
    load_sqlite_vec,
)
from magallan.adapters.storage.sqlite_fts import (
    SYMBOL_SELECT_COLUMNS,
    _row_to_symbol_chunk,
    sync_skeleton_fts,
    sync_symbols_fts,
)
from magallan.adapters.storage.sqlite_health import (
    inspect_db_readonly,
    resolve_settings_db_path,
    unlink_db_artifacts,
    validate_workspace_root,
)
from magallan.adapters.storage.sqlite_store import SqliteIndexStore
from magallan.clock import utc_now
from magallan.config import MagallanSettings, load_settings
from magallan.domain.contracts import FileSkeleton, IndexStatusReason
from magallan.domain.indexing import RecoveryMethod, RecoveryResult, check_ssd_free_space
from magallan.errors import StorageError

BACKUP_SUFFIX = ".bak"
BACKUP_SSD_BUFFER_BYTES = 50_000_000
FTS_REBUILD_BATCH_SIZE = 200
REPAIRABLE_REASONS = frozenset({IndexStatusReason.CORRUPT_DB, IndexStatusReason.SCHEMA_MISMATCH})


def resolve_backup_path(
    workspace_root: Path,
    settings: MagallanSettings | None = None,
) -> Path:
    """Return validated backup snapshot path alongside index.db."""
    effective = settings or load_settings()
    root = validate_workspace_root(workspace_root)
    db_path = resolve_settings_db_path(root, effective)
    return db_path.with_name(f"{db_path.name}{BACKUP_SUFFIX}")


def _verify_sqlite_file(db_file: Path, settings: MagallanSettings) -> bool:
    if not db_file.is_file():
        return False
    try:
        with closing(
            sqlite3.connect(
                f"{db_file.as_uri()}?mode=ro",
                uri=True,
                timeout=settings.busy_timeout_ms / 1000.0,
            )
        ) as conn:
            apply_connection_pragmas(conn, settings, read_only=True)
            row = conn.execute("PRAGMA quick_check").fetchone()
            return row is not None and str(row[0]).lower() == "ok"
    except sqlite3.Error:
        return False


def create_db_backup(
    workspace_root: Path,
    *,
    settings: MagallanSettings | None = None,
    free_bytes_fn: Callable[[], int] | None = None,
) -> Path:
    """Create a safe online SQLite snapshot (.bak) after verifying free SSD space."""
    effective = settings or load_settings()
    root = validate_workspace_root(workspace_root)
    db_path = resolve_settings_db_path(root, effective)
    if not db_path.is_file():
        raise StorageError(f"Cannot back up missing index database: {db_path}")
    total_db_bytes = sum(
        p.stat().st_size for s in ("", "-wal") if (p := Path(f"{db_path}{s}")).is_file()
    )
    free_bytes = (
        free_bytes_fn() if free_bytes_fn is not None else shutil.disk_usage(db_path.parent).free
    )
    ssd = check_ssd_free_space(free_bytes, total_db_bytes, buffer_bytes=BACKUP_SSD_BUFFER_BYTES)
    if not ssd.allowed:
        raise StorageError(ssd.reason, code="insufficient_disk_space", retryable=True)
    bak_path = resolve_backup_path(root, effective)
    tmp_bak = bak_path.with_name(f"{bak_path.name}.tmp")
    bak_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with (
            closing(
                sqlite3.connect(
                    f"{db_path.as_uri()}?mode=ro",
                    uri=True,
                    timeout=effective.busy_timeout_ms / 1000.0,
                )
            ) as src_conn,
            closing(sqlite3.connect(str(tmp_bak))) as dst_conn,
        ):
            apply_connection_pragmas(src_conn, effective, read_only=True)
            src_conn.backup(dst_conn)
        if not _verify_sqlite_file(tmp_bak, effective):
            raise StorageError("Backup verification failed integrity check.")
        os.replace(tmp_bak, bak_path)
        return bak_path
    except sqlite3.Error as exc:
        if tmp_bak.exists():
            tmp_bak.unlink()
        raise StorageError(f"Failed to create SQLite backup: {exc}") from exc
    except StorageError:
        if tmp_bak.exists():
            tmp_bak.unlink()
        raise


def restore_db_from_backup(
    workspace_root: Path,
    *,
    settings: MagallanSettings | None = None,
) -> bool:
    """Restore index.db from .bak only after validating the snapshot's integrity."""
    effective = settings or load_settings()
    root = validate_workspace_root(workspace_root)
    db_path = resolve_settings_db_path(root, effective)
    bak_path = resolve_backup_path(root, effective)
    if not _verify_sqlite_file(bak_path, effective):
        return False
    tmp_restore = db_path.with_name(f"{db_path.name}.restore_tmp")
    try:
        shutil.copy2(bak_path, tmp_restore)
        unlink_db_artifacts(db_path)
        os.replace(tmp_restore, db_path)
        return _verify_sqlite_file(db_path, effective)
    except (OSError, StorageError):
        if tmp_restore.exists():
            tmp_restore.unlink()
        return False


def _rebuild_fts_preserving_vectors(
    db_path: Path,
    settings: MagallanSettings,
) -> bool:
    try:
        with closing(
            sqlite3.connect(str(db_path), timeout=settings.busy_timeout_ms / 1000.0)
        ) as conn:
            apply_connection_pragmas(conn, settings, read_only=False)
            load_sqlite_vec(conn)
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("REINDEX")
            conn.execute("DROP TABLE IF EXISTS symbols_fts")
            conn.execute("DROP TABLE IF EXISTS skeletons_fts")
            for stmt in SCHEMA_FTS_STATEMENTS:
                conn.execute(stmt)
            for idx_stmt in SCHEMA_INDEX_STATEMENTS:
                conn.execute(idx_stmt)
            _repopulate_fts_tables(conn)
            conn.commit()
        return True
    except sqlite3.Error:
        return False


def _row_to_file_skeleton(row: tuple[object, ...]) -> FileSkeleton:
    return FileSkeleton(
        file_path=str(row[0]),
        language=str(row[1]),
        file_hash=str(row[2]),
        skeleton_text=str(row[3]),
        token_count=int(str(row[4])),
        line_count=int(str(row[5])),
        indexed_at=datetime.fromisoformat(str(row[6])),
    )


def _repopulate_fts_tables(connection: sqlite3.Connection) -> None:
    file_rows = connection.execute(
        "SELECT file_path, language, file_hash, skeleton_text, token_count, line_count, indexed_at "
        "FROM files ORDER BY file_path ASC"
    ).fetchall()
    for row in file_rows:
        sync_skeleton_fts(connection, _row_to_file_skeleton(row))

    last_rowid = 0
    while True:
        sym_rows = connection.execute(
            f"SELECT rowid, {SYMBOL_SELECT_COLUMNS} FROM symbols "
            "WHERE rowid > ? ORDER BY rowid ASC LIMIT ?",
            (last_rowid, FTS_REBUILD_BATCH_SIZE),
        ).fetchall()
        if not sym_rows:
            break
        last_rowid = int(sym_rows[-1][0])
        chunks = tuple(_row_to_symbol_chunk(row[1:]) for row in sym_rows)
        sync_symbols_fts(connection, chunks)


def repair_sqlite_non_destructive(
    workspace_root: Path,
    *,
    settings: MagallanSettings | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> RecoveryResult:
    """Attempt healthy check -> in-place FTS5/REINDEX repair -> .bak restore -> rebuild."""
    effective = settings or load_settings()
    root = validate_workspace_root(workspace_root)
    db_path = resolve_settings_db_path(root, effective)
    with SqliteIndexStore(root, settings=effective, clock=clock) as store:
        health = store.health()
        if health.is_healthy:
            return RecoveryResult(
                method=RecoveryMethod.HEALTHY,
                preserved_vectors=True,
                detail="Index database passed integrity and schema checks.",
            )
        can_try_in_place = (
            db_path.is_file()
            and health.status_reason in REPAIRABLE_REASONS
            and _rebuild_fts_preserving_vectors(db_path, effective)
            and store.health().is_healthy
        )
        if can_try_in_place:
            return RecoveryResult(
                method=RecoveryMethod.REPAIRED_IN_PLACE,
                preserved_vectors=True,
                detail="Rebuilt WAL, indexes, and FTS5 tables while preserving vectors.",
            )
        if restore_db_from_backup(root, settings=effective) and store.health().is_healthy:
            return RecoveryResult(
                method=RecoveryMethod.RESTORED_BACKUP,
                preserved_vectors=True,
                detail="Restored healthy database snapshot from .bak backup.",
            )
        store.bootstrap()
        return RecoveryResult(
            method=RecoveryMethod.REBUILT_FRESH,
            preserved_vectors=False,
            detail="Initialized fresh index database after unrecoverable state.",
        )


def verify_backup_snapshot(
    workspace_root: Path,
    *,
    settings: MagallanSettings | None = None,
) -> bool:
    """Return True when the workspace .bak snapshot exists and passes PRAGMA quick_check."""
    effective = settings or load_settings()
    bak_path = resolve_backup_path(workspace_root, effective)
    return _verify_sqlite_file(bak_path, effective)


def _check_restore_ssd(
    bak_path: Path,
    db_path: Path,
    free_bytes_fn: Callable[[], int] | None,
) -> None:
    free_bytes = (
        free_bytes_fn() if free_bytes_fn is not None else shutil.disk_usage(db_path.parent).free
    )
    ssd = check_ssd_free_space(
        free_bytes, bak_path.stat().st_size, buffer_bytes=BACKUP_SSD_BUFFER_BYTES
    )
    if not ssd.allowed:
        raise StorageError(ssd.reason, code="insufficient_disk_space", retryable=True)


def recover_db_safely(
    workspace_root: Path,
    *,
    settings: MagallanSettings | None = None,
    free_bytes_fn: Callable[[], int] | None = None,
) -> RecoveryResult | None:
    """Try healthy check -> in-place FTS5/REINDEX repair -> .bak restore without wiping."""
    effective = settings or load_settings()
    root = validate_workspace_root(workspace_root)
    db_path = resolve_settings_db_path(root, effective)
    health = inspect_db_readonly(db_path, effective)
    if health.is_healthy:
        return RecoveryResult(
            method=RecoveryMethod.HEALTHY,
            preserved_vectors=True,
            detail="Index database is already healthy.",
        )
    can_try_in_place = (
        db_path.is_file()
        and health.status_reason in REPAIRABLE_REASONS
        and _rebuild_fts_preserving_vectors(db_path, effective)
        and inspect_db_readonly(db_path, effective).is_healthy
    )
    if can_try_in_place:
        return RecoveryResult(
            method=RecoveryMethod.REPAIRED_IN_PLACE,
            preserved_vectors=True,
            detail="Repaired WAL, indexes, and FTS5 tables in place while keeping vectors.",
        )
    bak_path = resolve_backup_path(root, effective)
    if _verify_sqlite_file(bak_path, effective):
        _check_restore_ssd(bak_path, db_path, free_bytes_fn)
        if restore_db_from_backup(root, settings=effective) and (
            inspect_db_readonly(db_path, effective).is_healthy
        ):
            return RecoveryResult(
                method=RecoveryMethod.RESTORED_BACKUP,
                preserved_vectors=True,
                detail="Restored healthy index database from verified .bak snapshot.",
            )
    return None
