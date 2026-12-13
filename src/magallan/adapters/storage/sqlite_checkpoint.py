"""SQLite meta-backed pause/resume adapter implementing CheckpointStore."""

import json
import sqlite3
from pathlib import Path
from types import TracebackType

from pydantic import ValidationError

from magallan.adapters.storage.schema import apply_connection_pragmas
from magallan.adapters.storage.sqlite_health import (
    resolve_workspace_db_path,
    validate_workspace_root,
)
from magallan.config import MagallanSettings, load_settings
from magallan.domain.indexing import IndexingCheckpoint
from magallan.errors import StorageError

CHECKPOINT_META_KEY = "indexing_checkpoint"


class SqliteCheckpointStore:
    """Persist resumable indexing bookmarks safely inside the SQLite meta table."""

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

    def __enter__(self) -> "SqliteCheckpointStore":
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

    def load_checkpoint(self) -> IndexingCheckpoint | None:
        """Read saved checkpoint JSON read-only, returning None if DB or key is absent."""
        if not self._db_path.is_file():
            return None
        conn = self._open_connection(read_only=True)
        try:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = ?",
                (CHECKPOINT_META_KEY,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Failed to read indexing checkpoint: {exc}") from exc
        finally:
            conn.close()
        if row is None:
            return None
        try:
            payload = json.loads(str(row[0]))
            return IndexingCheckpoint.model_validate(payload)
        except (ValueError, TypeError, ValidationError) as exc:
            raise StorageError(f"Corrupt indexing checkpoint payload: {exc}") from exc

    def save_checkpoint(self, checkpoint: IndexingCheckpoint) -> None:
        """Atomically persist IndexingCheckpoint into SQLite meta."""
        if not self._db_path.is_file():
            raise StorageError(f"Index database does not exist: {self._db_path}")
        serialized = checkpoint.model_dump_json()
        conn = self._open_connection(read_only=False)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (CHECKPOINT_META_KEY, serialized),
            )
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            raise StorageError(f"Failed to save indexing checkpoint: {exc}") from exc
        finally:
            conn.close()

    def clear_checkpoint(self) -> bool:
        """Delete saved checkpoint bookmark idempotently, returning True if one existed."""
        if not self._db_path.is_file():
            return False
        conn = self._open_connection(read_only=False)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "DELETE FROM meta WHERE key = ?",
                (CHECKPOINT_META_KEY,),
            )
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            conn.rollback()
            raise StorageError(f"Failed to clear indexing checkpoint: {exc}") from exc
        finally:
            conn.close()

    def _open_connection(self, *, read_only: bool) -> sqlite3.Connection:
        timeout_seconds = self._settings.busy_timeout_ms / 1000.0
        target = f"{self._db_path.as_uri()}?mode=ro" if read_only else str(self._db_path)
        try:
            conn = sqlite3.connect(target, uri=read_only, timeout=timeout_seconds)
            apply_connection_pragmas(conn, self._settings, read_only=read_only)
            return conn
        except sqlite3.Error as exc:
            raise StorageError(f"Failed to open SQLite checkpoint DB: {exc}") from exc
