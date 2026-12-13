"""Read-only SQLite keyset stream adapter implementing SymbolEmbeddingQueue."""

import sqlite3
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import TypeVar

from magallan.adapters.storage.schema import apply_connection_pragmas
from magallan.adapters.storage.sqlite_fts import SYMBOL_SELECT_COLUMNS, _row_to_symbol_chunk
from magallan.adapters.storage.sqlite_health import (
    resolve_workspace_db_path,
    validate_workspace_root,
)
from magallan.config import MagallanSettings, load_settings
from magallan.domain.contracts import SymbolChunk, require_strict_int
from magallan.errors import StorageError

_QueueResultT = TypeVar("_QueueResultT")
MAX_QUEUE_BATCH_LIMIT = 1000


class SqliteEmbeddingQueue:
    """Stream unembedded SymbolChunks in A-to-Z keyset batches using O(1) RAM."""

    def __init__(
        self,
        workspace_root: Path,
        settings: MagallanSettings | None = None,
    ) -> None:
        self._settings = settings or load_settings()
        self._workspace_root = validate_workspace_root(workspace_root)
        self._db_path = resolve_workspace_db_path(
            self._workspace_root, self._settings.db_relative_path
        )

    def __enter__(self) -> "SqliteEmbeddingQueue":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close hook matching resource lifecycle conventions (connections are short-lived)."""
        return

    def count_unembedded_symbols(self) -> int:
        """Return total count of indexed symbols currently waiting with is_embedded = 0."""

        def _query(connection: sqlite3.Connection) -> int:
            row = connection.execute(
                "SELECT COUNT(*) FROM symbols WHERE is_embedded = 0"
            ).fetchone()
            return int(row[0]) if row is not None else 0

        return self._run_read(_query)

    def fetch_unembedded_batch(
        self,
        *,
        after_symbol_id: str = "",
        limit: int = 64,
    ) -> tuple[SymbolChunk, ...]:
        """Fetch next deterministic A-to-Z batch of unembedded symbols after cursor."""
        checked_limit = min(
            MAX_QUEUE_BATCH_LIMIT,
            require_strict_int(limit, "limit", minimum=1),
        )
        if not isinstance(after_symbol_id, str):
            raise StorageError("after_symbol_id must be a string.")

        def _query(connection: sqlite3.Connection) -> tuple[SymbolChunk, ...]:
            rows = connection.execute(
                f"SELECT {SYMBOL_SELECT_COLUMNS} FROM symbols "
                "WHERE is_embedded = 0 AND symbol_id > ? "
                "ORDER BY symbol_id ASC LIMIT ?",
                (after_symbol_id, checked_limit),
            ).fetchall()
            return tuple(_row_to_symbol_chunk(row) for row in rows)

        return self._run_read(_query)

    def _run_read(self, operation: Callable[[sqlite3.Connection], _QueueResultT]) -> _QueueResultT:
        if not self._db_path.is_file():
            raise StorageError(f"Index database does not exist: {self._db_path}")
        try:
            connection = sqlite3.connect(
                f"{self._db_path.as_uri()}?mode=ro",
                uri=True,
                timeout=self._settings.busy_timeout_ms / 1000.0,
            )
            apply_connection_pragmas(connection, self._settings, read_only=True)
        except sqlite3.Error as exc:
            raise StorageError(f"Failed to open SQLite index for queue read: {exc}") from exc
        try:
            return operation(connection)
        except sqlite3.Error as exc:
            raise StorageError(f"SQLite queue read failed: {exc}") from exc
        finally:
            connection.close()
