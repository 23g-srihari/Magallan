"""Workspace path validation and read-only health checks for SqliteIndexStore."""

import sqlite3
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from magallan.adapters.storage.schema import (
    META_EMBEDDING_DIM_KEY,
    META_EMBEDDING_MODEL_KEY,
    META_LAST_SYNCED_AT_KEY,
    META_SCHEMA_VERSION_KEY,
    REQUIRED_TABLES,
    SCHEMA_VERSION,
    apply_connection_pragmas,
    load_sqlite_vec,
)
from magallan.config import MagallanSettings
from magallan.domain.contracts import (
    IndexHealth,
    IndexStatusReason,
    normalize_repo_path,
)
from magallan.domain.contracts.base import require_utc_datetime
from magallan.errors import StorageError

WAL_SUFFIXES = ("-wal", "-shm", "-journal")


def normalize_query_path(file_path: str) -> str:
    """Normalize a repository-relative path or raise a non-retryable StorageError."""
    try:
        return normalize_repo_path(file_path)
    except ValueError as exc:
        raise StorageError(
            f"Invalid repository path {file_path!r}: {exc}",
            code="invalid_repo_path",
            context={"file_path": str(file_path)},
            retryable=False,
        ) from exc


def validate_workspace_root(workspace_root: Path) -> Path:
    """Ensure workspace_root is an existing directory and return its resolved Path."""
    if not isinstance(workspace_root, Path):
        raise StorageError("workspace_root must be a pathlib.Path.", retryable=False)
    if not workspace_root.exists() or not workspace_root.is_dir():
        raise StorageError(
            f"Workspace root directory does not exist: {workspace_root}",
            code="invalid_workspace_root",
            context={"workspace_root": str(workspace_root)},
            retryable=False,
        )
    return workspace_root.resolve()


def resolve_workspace_db_path(
    resolved_root: Path,
    db_relative_path: str,
    *,
    index_storage_dir: str | None = None,
) -> Path:
    """Resolve DB path in global storage dir or strictly inside resolved_root."""
    if index_storage_dir is not None:
        base_dir = Path(index_storage_dir).expanduser().resolve(strict=False)
        resolved_db = (base_dir / "index.db").resolve(strict=False)
    else:
        resolved_db = (resolved_root / db_relative_path).resolve(strict=False)
        if not resolved_db.is_relative_to(resolved_root):
            raise StorageError(
                "Database path escapes workspace root.",
                code="invalid_db_path",
                context={"db_path": str(resolved_db)},
                retryable=False,
            )
    if resolved_db.exists() and resolved_db.is_dir():
        raise StorageError(
            f"Database path points to a directory: {resolved_db}",
            code="invalid_db_path",
            context={"db_path": str(resolved_db)},
            retryable=False,
        )
    return resolved_db


def resolve_settings_db_path(resolved_root: Path, settings: MagallanSettings) -> Path:
    """Resolve index.db path from settings supporting both AppData and local modes."""
    return resolve_workspace_db_path(
        resolved_root,
        settings.db_relative_path,
        index_storage_dir=settings.index_storage_dir,
    )


def unlink_db_artifacts(db_path: Path) -> None:
    """Remove index.db and any companion -wal/-shm/-journal files safely."""
    companion_paths = tuple(Path(f"{db_path}{suffix}") for suffix in WAL_SUFFIXES)
    for target_path in (db_path, *companion_paths):
        if target_path.exists():
            if target_path.is_dir():
                raise StorageError(
                    f"Cannot remove directory blocking database path: {target_path}",
                    code="invalid_db_path",
                    context={"path": str(target_path)},
                    retryable=False,
                )
            try:
                target_path.unlink()
            except OSError as exc:
                raise StorageError(
                    f"Unable to remove stale database artifact {target_path}: {exc}",
                    code="db_locked_or_unwritable",
                    context={"path": str(target_path)},
                    retryable=True,
                ) from exc


def _unhealthy_report(reason: IndexStatusReason, *, db_exists: bool) -> IndexHealth:
    return IndexHealth(
        db_exists=db_exists,
        is_healthy=False,
        total_files=0,
        total_symbols=0,
        embedded_symbols=0,
        last_synced_at=None,
        status_reason=reason,
    )


def _meta_matches_settings(connection: sqlite3.Connection, settings: MagallanSettings) -> bool:
    expected_meta = (
        (META_SCHEMA_VERSION_KEY, str(SCHEMA_VERSION)),
        (META_EMBEDDING_DIM_KEY, str(settings.embedding_dim)),
        (META_EMBEDDING_MODEL_KEY, settings.embedding_model),
    )
    for meta_key, expected_value in expected_meta:
        row = connection.execute(
            "SELECT value FROM meta WHERE key = ?",
            (meta_key,),
        ).fetchone()
        if row is None or str(row[0]) != expected_value:
            return False
    return True


def _read_health_snapshot(
    connection: sqlite3.Connection,
    settings: MagallanSettings,
) -> IndexHealth:
    quick_row = connection.execute("PRAGMA quick_check(1)").fetchone()
    if quick_row is None or quick_row[0] != "ok":
        return _unhealthy_report(IndexStatusReason.CORRUPT_DB, db_exists=True)
    table_rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    existing_tables = {str(row[0]) for row in table_rows}
    if not REQUIRED_TABLES.issubset(existing_tables):
        return _unhealthy_report(IndexStatusReason.CORRUPT_DB, db_exists=True)
    if not _meta_matches_settings(connection, settings):
        return _unhealthy_report(IndexStatusReason.SCHEMA_MISMATCH, db_exists=True)
    file_count_row = connection.execute("SELECT COUNT(*) FROM files").fetchone()
    symbol_stats_row = connection.execute(
        "SELECT COUNT(*), COALESCE(SUM(CASE WHEN is_embedded = 1 THEN 1 ELSE 0 END), 0) "
        "FROM symbols"
    ).fetchone()
    sync_row = connection.execute(
        "SELECT value FROM meta WHERE key = ?",
        (META_LAST_SYNCED_AT_KEY,),
    ).fetchone()
    last_synced_at = (
        require_utc_datetime(datetime.fromisoformat(str(sync_row[0])))
        if sync_row is not None and str(sync_row[0]).strip()
        else None
    )
    return IndexHealth(
        db_exists=True,
        is_healthy=True,
        total_files=int(file_count_row[0]) if file_count_row is not None else 0,
        total_symbols=int(symbol_stats_row[0]) if symbol_stats_row is not None else 0,
        embedded_symbols=int(symbol_stats_row[1]) if symbol_stats_row is not None else 0,
        last_synced_at=last_synced_at,
        status_reason=IndexStatusReason.HEALTHY,
    )


def inspect_db_readonly(db_path: Path, settings: MagallanSettings) -> IndexHealth:
    """Inspect an index database strictly read-only without creating or mutating files."""
    if not db_path.exists():
        return _unhealthy_report(IndexStatusReason.MISSING, db_exists=False)
    if db_path.stat().st_size == 0:
        return _unhealthy_report(IndexStatusReason.CORRUPT_DB, db_exists=True)
    ro_uri = f"{db_path.as_uri()}?mode=ro"
    timeout_seconds = settings.busy_timeout_ms / 1000.0
    inspect_conn: sqlite3.Connection | None = None
    try:
        inspect_conn = sqlite3.connect(ro_uri, uri=True, timeout=timeout_seconds)
        load_sqlite_vec(inspect_conn)
        apply_connection_pragmas(inspect_conn, settings, read_only=True)
        return _read_health_snapshot(inspect_conn, settings)
    except (sqlite3.Error, ValueError, ValidationError, StorageError):
        return _unhealthy_report(IndexStatusReason.CORRUPT_DB, db_exists=True)
    finally:
        if inspect_conn is not None:
            inspect_conn.close()
