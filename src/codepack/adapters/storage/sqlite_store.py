"""Self-healing SQLite IndexStore adapter with WAL tuning and strict RAM caps."""

import logging
import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import TracebackType

from pydantic import ValidationError

from codepack.adapters.storage.schema import (
    META_CREATED_AT_KEY,
    META_LAST_SYNCED_AT_KEY,
    META_SCHEMA_VERSION_KEY,
    REQUIRED_TABLES,
    SCHEMA_INDEX_STATEMENTS,
    SCHEMA_TABLE_STATEMENTS,
    SCHEMA_VERSION,
    apply_connection_pragmas,
)
from codepack.clock import utc_now
from codepack.config import CodePackSettings, load_settings
from codepack.domain.contracts import IndexHealth, IndexStatusReason
from codepack.domain.contracts.base import require_utc_datetime
from codepack.errors import StorageError

logger = logging.getLogger(__name__)
WAL_SUFFIXES = ("-wal", "-shm", "-journal")


def _companion_db_paths(db_path: Path) -> tuple[Path, ...]:
    return tuple(Path(f"{db_path}{suffix}") for suffix in WAL_SUFFIXES)


def _validate_workspace_root(workspace_root: Path) -> Path:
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


def _resolve_workspace_db_path(resolved_root: Path, db_relative_path: str) -> Path:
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


def _unlink_db_artifacts(db_path: Path) -> None:
    for target_path in (db_path, *_companion_db_paths(db_path)):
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


def _read_health_snapshot(connection: sqlite3.Connection) -> IndexHealth:
    quick_row = connection.execute("PRAGMA quick_check(1)").fetchone()
    if quick_row is None or quick_row[0] != "ok":
        return _unhealthy_report(IndexStatusReason.CORRUPT_DB, db_exists=True)
    table_rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    existing_tables = {str(row[0]) for row in table_rows}
    if not REQUIRED_TABLES.issubset(existing_tables):
        return _unhealthy_report(IndexStatusReason.CORRUPT_DB, db_exists=True)
    version_row = connection.execute(
        "SELECT value FROM meta WHERE key = ?",
        (META_SCHEMA_VERSION_KEY,),
    ).fetchone()
    if version_row is None or str(version_row[0]) != str(SCHEMA_VERSION):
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


def _inspect_db_readonly(db_path: Path, settings: CodePackSettings) -> IndexHealth:
    if not db_path.exists():
        return _unhealthy_report(IndexStatusReason.MISSING, db_exists=False)
    if db_path.stat().st_size == 0:
        return _unhealthy_report(IndexStatusReason.CORRUPT_DB, db_exists=True)
    ro_uri = f"{db_path.as_uri()}?mode=ro"
    timeout_seconds = settings.busy_timeout_ms / 1000.0
    inspect_conn: sqlite3.Connection | None = None
    try:
        inspect_conn = sqlite3.connect(ro_uri, uri=True, timeout=timeout_seconds)
        apply_connection_pragmas(inspect_conn, settings, read_only=True)
        return _read_health_snapshot(inspect_conn)
    except (sqlite3.Error, ValueError, ValidationError):
        return _unhealthy_report(IndexStatusReason.CORRUPT_DB, db_exists=True)
    finally:
        if inspect_conn is not None:
            inspect_conn.close()


class SqliteIndexStore:
    """Self-healing SQLite repository adapter enforcing WAL mode and strict RAM caps."""

    def __init__(
        self,
        workspace_root: Path,
        settings: CodePackSettings | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._settings = settings or load_settings()
        self._clock = clock
        self._workspace_root = _validate_workspace_root(workspace_root)
        self._db_path = _resolve_workspace_db_path(
            self._workspace_root,
            self._settings.db_relative_path,
        )
        self._connection: sqlite3.Connection | None = None

    @property
    def db_path(self) -> Path:
        """Return the resolved path to the managed SQLite database file."""
        return self._db_path

    def __enter__(self) -> "SqliteIndexStore":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close the active SQLite connection cleanly."""
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def health(self) -> IndexHealth:
        """Inspect index database health read-only without creating or mutating files."""
        self._db_path = _resolve_workspace_db_path(
            self._workspace_root,
            self._settings.db_relative_path,
        )
        return _inspect_db_readonly(self._db_path, self._settings)

    def bootstrap(self) -> IndexHealth:
        """Ensure a healthy WAL-tuned database exists, self-healing if corrupt or mismatched."""
        created_at = require_utc_datetime(self._clock())
        self.close()
        self._db_path = _resolve_workspace_db_path(
            self._workspace_root,
            self._settings.db_relative_path,
        )
        existing = _inspect_db_readonly(self._db_path, self._settings)
        if existing.is_healthy:
            self._connection = self._open_rw_connection()
            return existing
        reason = existing.status_reason
        if reason in {IndexStatusReason.CORRUPT_DB, IndexStatusReason.SCHEMA_MISMATCH}:
            logger.warning(
                "Rebuilding CodePack index database at %s (reason=%s).",
                self._db_path,
                reason.value,
            )
        _unlink_db_artifacts(self._db_path)
        self._connection = self._initialize_fresh_database(created_at)
        final_reason = self._map_bootstrap_reason(reason)
        return IndexHealth(
            db_exists=True,
            is_healthy=True,
            total_files=0,
            total_symbols=0,
            embedded_symbols=0,
            last_synced_at=None,
            status_reason=final_reason,
        )

    def _map_bootstrap_reason(self, prior_reason: IndexStatusReason | None) -> IndexStatusReason:
        if prior_reason == IndexStatusReason.CORRUPT_DB:
            return IndexStatusReason.RECOVERED_CORRUPT_DB
        if prior_reason == IndexStatusReason.SCHEMA_MISMATCH:
            return IndexStatusReason.REBUILT_SCHEMA_MISMATCH
        return IndexStatusReason.CREATED_FRESH

    def _open_rw_connection(self) -> sqlite3.Connection:
        timeout_seconds = self._settings.busy_timeout_ms / 1000.0
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self._db_path, timeout=timeout_seconds)
            apply_connection_pragmas(connection, self._settings, read_only=False)
            journal_row = connection.execute("PRAGMA journal_mode").fetchone()
            if journal_row is None or str(journal_row[0]).lower() != "wal":
                raise StorageError(
                    "SQLite failed to enable WAL journal mode.",
                    code="wal_unavailable",
                    context={"db_path": str(self._db_path)},
                    retryable=False,
                )
            return connection
        except StorageError:
            if connection is not None:
                connection.close()
            raise
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            raise StorageError(
                f"Failed to open SQLite database {self._db_path}: {exc}",
                code="sqlite_open_failed",
                context={"db_path": str(self._db_path)},
                retryable=True,
            ) from exc

    def _initialize_fresh_database(self, created_at: datetime) -> sqlite3.Connection:
        try:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(
                f"Cannot create database directory {self._db_path.parent}: {exc}",
                code="db_dir_create_failed",
                context={"db_dir": str(self._db_path.parent)},
                retryable=True,
            ) from exc
        connection = self._open_rw_connection()
        try:
            with connection:
                for table_sql in SCHEMA_TABLE_STATEMENTS:
                    connection.execute(table_sql)
                for index_sql in SCHEMA_INDEX_STATEMENTS:
                    connection.execute(index_sql)
                connection.execute(
                    "INSERT INTO meta (key, value) VALUES (?, ?)",
                    (META_SCHEMA_VERSION_KEY, str(SCHEMA_VERSION)),
                )
                connection.execute(
                    "INSERT INTO meta (key, value) VALUES (?, ?)",
                    (META_CREATED_AT_KEY, created_at.isoformat()),
                )
        except sqlite3.Error as exc:
            connection.close()
            raise StorageError(
                f"Failed to initialize SQLite schema in {self._db_path}: {exc}",
                code="schema_init_failed",
                context={"db_path": str(self._db_path)},
                retryable=True,
            ) from exc
        return connection
