"""Self-healing SQLite IndexStore adapter with WAL tuning and strict RAM caps."""

import logging
import sqlite3
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import TypeVar

from magallan.adapters.storage.schema import (
    META_CREATED_AT_KEY,
    META_EMBEDDING_DIM_KEY,
    META_EMBEDDING_MODEL_KEY,
    META_SCHEMA_VERSION_KEY,
    SCHEMA_FTS_STATEMENTS,
    SCHEMA_INDEX_STATEMENTS,
    SCHEMA_TABLE_STATEMENTS,
    SCHEMA_VERSION,
    apply_connection_pragmas,
    build_vector_table_statement,
    load_sqlite_vec,
)
from magallan.adapters.storage.sqlite_files import (
    delete_file_tx,
    fetch_file_edges,
    fetch_file_skeleton,
    fetch_file_symbols,
    fetch_indexed_files,
    upsert_parsed_file_tx,
)
from magallan.adapters.storage.sqlite_fts import (
    fetch_symbols_by_ids,
    query_code_locations,
    query_skeletons_fts,
    query_symbols_fts,
)
from magallan.adapters.storage.sqlite_health import (
    inspect_db_readonly,
    normalize_query_path,
    resolve_workspace_db_path,
    unlink_db_artifacts,
    validate_workspace_root,
)
from magallan.clock import utc_now
from magallan.config import MagallanSettings, load_settings
from magallan.domain.contracts import (
    CodeLocation,
    DependencyEdge,
    FileSkeleton,
    FileSyncResult,
    FtsSkeletonHit,
    FtsSymbolHit,
    IndexHealth,
    IndexStatusReason,
    ParsedFile,
    SymbolChunk,
    require_strict_int,
)
from magallan.domain.contracts.base import require_utc_datetime
from magallan.errors import StorageError

logger = logging.getLogger(__name__)
_QueryResultT = TypeVar("_QueryResultT")


class SqliteIndexStore:
    """Self-healing SQLite repository adapter enforcing WAL mode and strict RAM caps."""

    def __init__(
        self,
        workspace_root: Path,
        settings: MagallanSettings | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._settings = settings or load_settings()
        self._clock = clock
        self._workspace_root = validate_workspace_root(workspace_root)
        self._db_path = resolve_workspace_db_path(
            self._workspace_root, self._settings.db_relative_path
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
        self._db_path = resolve_workspace_db_path(
            self._workspace_root, self._settings.db_relative_path
        )
        return inspect_db_readonly(self._db_path, self._settings)

    def bootstrap(self) -> IndexHealth:
        """Ensure a healthy WAL-tuned database exists, self-healing if corrupt or mismatched."""
        created_at = require_utc_datetime(self._clock())
        self.close()
        self._db_path = resolve_workspace_db_path(
            self._workspace_root, self._settings.db_relative_path
        )
        existing = inspect_db_readonly(self._db_path, self._settings)
        if existing.is_healthy:
            self._connection = self._open_rw_connection()
            return existing
        reason = existing.status_reason
        if reason in {IndexStatusReason.CORRUPT_DB, IndexStatusReason.SCHEMA_MISMATCH}:
            logger.warning(
                "Rebuilding Magallan index database at %s (reason=%s).", self._db_path, reason.value
            )
        unlink_db_artifacts(self._db_path)
        self._connection = self._initialize_fresh_database(created_at)
        return IndexHealth(
            db_exists=True,
            is_healthy=True,
            total_files=0,
            total_symbols=0,
            embedded_symbols=0,
            last_synced_at=None,
            status_reason=self._map_bootstrap_reason(reason),
        )

    def upsert_parsed_file(self, parsed_file: ParsedFile) -> FileSyncResult:
        """Persist a ParsedFile using atomic line-shift diffing and edge replacement."""
        connection = self._ensure_rw_connection()
        try:
            return upsert_parsed_file_tx(connection, parsed_file)
        except sqlite3.Error as exc:
            raise StorageError(
                f"Failed to upsert parsed file {parsed_file.file_skeleton.file_path!r}: {exc}",
                code="sqlite_upsert_failed",
                context={"file_path": parsed_file.file_skeleton.file_path},
                retryable=True,
            ) from exc

    def delete_file(self, file_path: str) -> bool:
        """Delete a tracked file and cascade-remove its symbols, FTS, vectors, and edges."""
        clean_path = normalize_query_path(file_path)
        connection = self._ensure_rw_connection()
        try:
            return delete_file_tx(connection, clean_path)
        except sqlite3.Error as exc:
            raise StorageError(
                f"Failed to delete file {clean_path!r}: {exc}",
                code="sqlite_delete_failed",
                context={"file_path": clean_path},
                retryable=True,
            ) from exc

    def get_file_skeleton(self, file_path: str) -> FileSkeleton | None:
        """Return stored FileSkeleton for a normalized repo path, or None if absent."""
        clean_path = normalize_query_path(file_path)
        return self._run_readonly_query(
            lambda conn: fetch_file_skeleton(conn, clean_path), default_value=None
        )

    def get_file_symbols(self, file_path: str) -> tuple[SymbolChunk, ...]:
        """Return ordered SymbolChunks stored for a normalized repo path."""
        clean_path = normalize_query_path(file_path)
        return self._run_readonly_query(
            lambda conn: fetch_file_symbols(conn, clean_path), default_value=()
        )

    def get_symbols_by_ids(self, symbol_ids: Sequence[str]) -> dict[str, SymbolChunk]:
        """Batch-fetch indexed SymbolChunks keyed by symbol_id in one read query."""
        if not symbol_ids:
            return {}
        return self._run_readonly_query(
            lambda conn: fetch_symbols_by_ids(conn, symbol_ids), default_value={}
        )

    def get_file_edges(self, file_path: str) -> tuple[DependencyEdge, ...]:
        """Return ordered DependencyEdges stored for a normalized repo path."""
        clean_path = normalize_query_path(file_path)
        return self._run_readonly_query(
            lambda conn: fetch_file_edges(conn, clean_path), default_value=()
        )

    def list_indexed_files(self) -> frozenset[str]:
        """Return all repository paths currently tracked in the files table."""
        return self._run_readonly_query(fetch_indexed_files, default_value=frozenset())

    def search_symbols_fts(self, query: str, limit: int = 20) -> tuple[FtsSymbolHit, ...]:
        """Search indexed symbols using weighted dual-column FTS5 BM25 ranking."""
        checked_limit = require_strict_int(limit, "limit", minimum=1)
        return self._run_readonly_query(
            lambda conn: query_symbols_fts(conn, query, checked_limit), default_value=()
        )

    def search_skeletons_fts(self, query: str, limit: int = 20) -> tuple[FtsSkeletonHit, ...]:
        """Search collapsed file skeletons using weighted dual-column FTS5 BM25 ranking."""
        checked_limit = require_strict_int(limit, "limit", minimum=1)
        return self._run_readonly_query(
            lambda conn: query_skeletons_fts(conn, query, checked_limit), default_value=()
        )

    def find_code_locations(self, query: str, limit: int = 50) -> tuple[CodeLocation, ...]:
        """Locate exact file_path:line matches across symbols and skeletons via FTS5."""
        checked_limit = require_strict_int(limit, "limit", minimum=1)
        return self._run_readonly_query(
            lambda conn: query_code_locations(conn, query, checked_limit), default_value=()
        )

    def _ensure_rw_connection(self) -> sqlite3.Connection:
        if self._connection is None or not self._db_path.exists():
            self.bootstrap()
        assert self._connection is not None
        return self._connection

    def _run_readonly_query(
        self, query_fn: Callable[[sqlite3.Connection], _QueryResultT], default_value: _QueryResultT
    ) -> _QueryResultT:
        if self._connection is not None and self._db_path.exists():
            try:
                return query_fn(self._connection)
            except sqlite3.Error as exc:
                raise StorageError(
                    f"SQLite read query failed on {self._db_path}: {exc}",
                    code="sqlite_read_failed",
                    context={"db_path": str(self._db_path)},
                    retryable=True,
                ) from exc
        if not self._db_path.exists():
            return default_value
        ro_uri = f"{self._db_path.as_uri()}?mode=ro"
        timeout_seconds = self._settings.busy_timeout_ms / 1000.0
        ro_conn: sqlite3.Connection | None = None
        try:
            ro_conn = sqlite3.connect(ro_uri, uri=True, timeout=timeout_seconds)
            load_sqlite_vec(ro_conn)
            apply_connection_pragmas(ro_conn, self._settings, read_only=True)
            return query_fn(ro_conn)
        except sqlite3.Error as exc:
            raise StorageError(
                f"Failed reading SQLite database {self._db_path}: {exc}",
                code="sqlite_read_failed",
                context={"db_path": str(self._db_path)},
                retryable=True,
            ) from exc
        finally:
            if ro_conn is not None:
                ro_conn.close()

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
            load_sqlite_vec(connection)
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
                for fts_sql in SCHEMA_FTS_STATEMENTS:
                    connection.execute(fts_sql)
                connection.execute(build_vector_table_statement(self._settings.embedding_dim))
                for index_sql in SCHEMA_INDEX_STATEMENTS:
                    connection.execute(index_sql)
                connection.executemany(
                    "INSERT INTO meta (key, value) VALUES (?, ?)",
                    [
                        (META_SCHEMA_VERSION_KEY, str(SCHEMA_VERSION)),
                        (META_EMBEDDING_DIM_KEY, str(self._settings.embedding_dim)),
                        (META_EMBEDDING_MODEL_KEY, self._settings.embedding_model),
                        (META_CREATED_AT_KEY, created_at.isoformat()),
                    ],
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
