"""SQLite VectorIndex adapter storing quantized bit + int8 symbol embeddings."""

import sqlite3
from collections.abc import Callable, Sequence
from pathlib import Path
from types import TracebackType
from typing import TypeVar

from magallan.adapters.storage.schema import apply_connection_pragmas, load_sqlite_vec
from magallan.adapters.storage.sqlite_health import (
    inspect_db_readonly,
    resolve_workspace_db_path,
    validate_workspace_root,
)
from magallan.adapters.storage.sqlite_vectors import (
    count_vectors,
    delete_symbol_vectors_by_ids,
    fetch_unembedded_symbol_ids,
    filter_unembedded_symbol_ids,
    search_vectors_two_pass,
    upsert_symbol_vectors_tx,
)
from magallan.config import MagallanSettings, load_settings
from magallan.domain.contracts import (
    IndexStatusReason,
    SymbolVectorInput,
    VectorSearchHit,
    require_strict_int,
)
from magallan.domain.retrieval import validate_and_normalize_vector
from magallan.errors import StorageError

_VectorQueryResultT = TypeVar("_VectorQueryResultT")


class SqliteVectorIndex:
    """Two-pass quantized bit + int8 semantic vector adapter backed by sqlite-vec."""

    def __init__(
        self,
        workspace_root: Path,
        settings: MagallanSettings | None = None,
    ) -> None:
        self._settings = settings or load_settings()
        self._workspace_root = validate_workspace_root(workspace_root)
        self._db_path = resolve_workspace_db_path(
            self._workspace_root,
            self._settings.db_relative_path,
        )
        self._connection: sqlite3.Connection | None = None

    @property
    def db_path(self) -> Path:
        """Return the resolved path to the managed SQLite database file."""
        return self._db_path

    def __enter__(self) -> "SqliteVectorIndex":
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

    def upsert_vectors(self, records: Sequence[SymbolVectorInput]) -> int:
        """Quantize and persist bit + int8 vectors for indexed symbols atomically."""
        for record in records:
            validate_and_normalize_vector(record.values, self._settings.embedding_dim)
        if not records:
            return 0
        connection = self._ensure_healthy_rw_connection()
        if connection is None:
            return 0
        try:
            return upsert_symbol_vectors_tx(connection, records, self._settings)
        except sqlite3.Error as exc:
            raise StorageError(
                f"Failed to upsert quantized symbol vectors: {exc}",
                code="sqlite_vector_upsert_failed",
                context={"db_path": str(self._db_path)},
                retryable=True,
            ) from exc

    def delete_vectors(self, symbol_ids: Sequence[str]) -> int:
        """Remove quantized vectors for deleted or stale symbol_ids inside a transaction."""
        if not symbol_ids:
            return 0
        connection = self._ensure_healthy_rw_connection()
        if connection is None:
            return 0
        try:
            with connection:
                return delete_symbol_vectors_by_ids(
                    connection,
                    symbol_ids,
                    reset_embedded_flag=True,
                )
        except sqlite3.Error as exc:
            raise StorageError(
                f"Failed to delete symbol vectors: {exc}",
                code="sqlite_vector_delete_failed",
                context={"db_path": str(self._db_path)},
                retryable=True,
            ) from exc

    def search_vectors(
        self,
        query_vector: Sequence[float],
        limit: int = 20,
    ) -> tuple[VectorSearchHit, ...]:
        """Run Pass-1 bit Hamming shortlist and Pass-2 int8 cosine rescoring."""
        checked_limit = require_strict_int(limit, "limit", minimum=1)
        validate_and_normalize_vector(query_vector, self._settings.embedding_dim)
        return self._run_readonly_query(
            lambda conn: search_vectors_two_pass(conn, query_vector, checked_limit, self._settings),
            default_value=(),
        )

    def count_embedded_vectors(self) -> int:
        """Return the number of symbols currently carrying stored quantized vectors."""
        return self._run_readonly_query(count_vectors, default_value=0)

    def list_unembedded_symbol_ids(self, limit: int = 100) -> tuple[str, ...]:
        """Return ordered symbol_ids whose is_embedded flag is still 0."""
        checked_limit = require_strict_int(limit, "limit", minimum=1)
        return self._run_readonly_query(
            lambda conn: fetch_unembedded_symbol_ids(conn, checked_limit),
            default_value=(),
        )

    def filter_unembedded_ids(self, symbol_ids: Sequence[str]) -> frozenset[str]:
        """Return candidate symbol_ids whose is_embedded flag is currently 0."""
        if not symbol_ids:
            return frozenset()
        return self._run_readonly_query(
            lambda conn: filter_unembedded_symbol_ids(conn, symbol_ids),
            default_value=frozenset(),
        )

    def _ensure_healthy_rw_connection(self) -> sqlite3.Connection | None:
        self._db_path = resolve_workspace_db_path(
            self._workspace_root,
            self._settings.db_relative_path,
        )
        if not self._db_path.exists():
            self.close()
            return None
        if self._connection is not None:
            return self._connection
        health = inspect_db_readonly(self._db_path, self._settings)
        if not health.is_healthy:
            if health.status_reason == IndexStatusReason.MISSING:
                return None
            raise StorageError(
                f"Cannot write vectors to unhealthy index DB (reason={health.status_reason}).",
                code="unhealthy_vector_store",
                context={"db_path": str(self._db_path)},
                retryable=True,
            )
        timeout_seconds = self._settings.busy_timeout_ms / 1000.0
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self._db_path, timeout=timeout_seconds)
            load_sqlite_vec(connection)
            apply_connection_pragmas(connection, self._settings, read_only=False)
            self._connection = connection
            return connection
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            raise StorageError(
                f"Failed to open SQLite vector database {self._db_path}: {exc}",
                code="sqlite_open_failed",
                context={"db_path": str(self._db_path)},
                retryable=True,
            ) from exc

    def _run_readonly_query(
        self,
        query_fn: Callable[[sqlite3.Connection], _VectorQueryResultT],
        default_value: _VectorQueryResultT,
    ) -> _VectorQueryResultT:
        if not self._db_path.exists():
            return default_value
        if self._connection is not None:
            try:
                return query_fn(self._connection)
            except sqlite3.Error as exc:
                raise StorageError(
                    f"SQLite vector read failed on {self._db_path}: {exc}",
                    code="sqlite_read_failed",
                    context={"db_path": str(self._db_path)},
                    retryable=True,
                ) from exc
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
                f"Failed reading SQLite vector database {self._db_path}: {exc}",
                code="sqlite_read_failed",
                context={"db_path": str(self._db_path)},
                retryable=True,
            ) from exc
        finally:
            if ro_conn is not None:
                ro_conn.close()
