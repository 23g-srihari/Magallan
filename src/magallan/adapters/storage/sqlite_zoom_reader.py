"""Read-only SQLite adapter implementing the ZoomIndexReader protocol."""

import sqlite3
from collections.abc import Callable, Sequence
from pathlib import Path
from types import TracebackType
from typing import TypeVar

from magallan.adapters.storage.schema import apply_connection_pragmas
from magallan.adapters.storage.sqlite_health import (
    normalize_query_path,
    resolve_workspace_db_path,
    validate_workspace_root,
)
from magallan.adapters.storage.sqlite_zoom_graph import (
    query_edges_by_kind,
    query_incoming_edges,
    query_outgoing_edges,
    query_symbol_candidates,
    query_symbol_parts,
    query_symbols_at_lines,
)
from magallan.adapters.storage.sqlite_zoom_queries import (
    query_folder_overview_data,
    query_repo_overview_data,
)
from magallan.config import MagallanSettings, load_settings
from magallan.domain.contracts import DependencyEdge, EdgeKind, SymbolChunk, require_strict_int
from magallan.domain.zoom import FolderSummaryInput, OverviewSummaryInput
from magallan.errors import StorageError

_ZoomQueryT = TypeVar("_ZoomQueryT")


class SqliteZoomReader:
    """Read-only SQLite zoom reader sharing WAL DB access without lock contention."""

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

    def __enter__(self) -> "SqliteZoomReader":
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

    def fetch_repo_overview_data(self, *, max_folders: int = 16) -> OverviewSummaryInput:
        """Return aggregated Zoom 1 repository metrics, docs, hubs, entrypoints, and folders."""
        checked = require_strict_int(max_folders, "max_folders", minimum=1)
        return self._run_readonly(
            lambda conn: query_repo_overview_data(conn, max_folders=checked),
            OverviewSummaryInput(),
        )

    def fetch_folder_overview_data(
        self, folder_path: str, *, max_items: int = 16
    ) -> FolderSummaryInput:
        """Return aggregated Zoom 2 metrics, subfolders, symbols, and edges for folder_path."""
        trimmed_folder = folder_path.strip().rstrip("/\\")
        clean = normalize_query_path(trimmed_folder)
        checked = require_strict_int(max_items, "max_items", minimum=1)
        return self._run_readonly(
            lambda conn: query_folder_overview_data(conn, clean, max_items=checked),
            FolderSummaryInput(folder_path=clean),
        )

    def lookup_symbols(self, identifier: str, *, limit: int = 25) -> tuple[SymbolChunk, ...]:
        """Resolve exact symbol_id, qualified_name, or short name candidates cleanly."""
        checked = require_strict_int(limit, "limit", minimum=1)
        return self._run_readonly(
            lambda conn: query_symbol_candidates(conn, identifier, limit=checked),
            (),
        )

    def fetch_symbol_parts(self, base_symbol_id: str) -> tuple[SymbolChunk, ...]:
        """Fetch ordered #part_1..N sub-blocks belonging to a giant split symbol."""
        return self._run_readonly(
            lambda conn: query_symbol_parts(conn, base_symbol_id),
            (),
        )

    def fetch_outgoing_edges(
        self,
        *,
        source_files: Sequence[str] = (),
        source_symbols: Sequence[str] = (),
        limit: int = 100,
    ) -> tuple[DependencyEdge, ...]:
        """Fetch bounded outgoing DependencyEdges from source files or symbols."""
        checked = require_strict_int(limit, "limit", minimum=1)
        return self._run_readonly(
            lambda conn: query_outgoing_edges(
                conn,
                source_files=source_files,
                source_symbols=source_symbols,
                limit=checked,
            ),
            (),
        )

    def fetch_incoming_edges(
        self,
        *,
        target_names: Sequence[str] = (),
        target_files: Sequence[str] = (),
        limit: int = 100,
    ) -> tuple[DependencyEdge, ...]:
        """Fetch bounded incoming DependencyEdges pointing to target names or files."""
        checked = require_strict_int(limit, "limit", minimum=1)
        return self._run_readonly(
            lambda conn: query_incoming_edges(
                conn,
                target_names=target_names,
                target_files=target_files,
                limit=checked,
            ),
            (),
        )

    def fetch_edges_by_kind(
        self,
        *,
        kinds: Sequence[EdgeKind],
        target_names: Sequence[str] = (),
        target_files: Sequence[str] = (),
        limit: int = 100,
    ) -> tuple[DependencyEdge, ...]:
        """Fetch bounded DependencyEdges filtered by EdgeKind (e.g., INHERITS/IMPLEMENTS)."""
        checked = require_strict_int(limit, "limit", minimum=1)
        return self._run_readonly(
            lambda conn: query_edges_by_kind(
                conn,
                kinds=kinds,
                target_names=target_names,
                target_files=target_files,
                limit=checked,
            ),
            (),
        )

    def fetch_symbols_at_lines(
        self,
        file_path: str,
        line_spans: Sequence[tuple[int, int]],
        *,
        limit: int = 25,
    ) -> tuple[SymbolChunk, ...]:
        """Fetch indexed SymbolChunks overlapping any modified 1-based line span."""
        clean = normalize_query_path(file_path)
        checked = require_strict_int(limit, "limit", minimum=1)
        return self._run_readonly(
            lambda conn: query_symbols_at_lines(conn, clean, line_spans, limit=checked),
            (),
        )

    def _run_readonly(
        self,
        query_fn: Callable[[sqlite3.Connection], _ZoomQueryT],
        default_value: _ZoomQueryT,
    ) -> _ZoomQueryT:
        self._db_path = resolve_workspace_db_path(
            self._workspace_root, self._settings.db_relative_path
        )
        if not self._db_path.exists():
            return default_value
        ro_uri = f"{self._db_path.as_uri()}?mode=ro"
        timeout_seconds = self._settings.busy_timeout_ms / 1000.0
        ro_conn: sqlite3.Connection | None = None
        try:
            ro_conn = sqlite3.connect(ro_uri, uri=True, timeout=timeout_seconds)
            apply_connection_pragmas(ro_conn, self._settings, read_only=True)
            return query_fn(ro_conn)
        except sqlite3.Error as exc:
            raise StorageError(
                f"Failed zoom query on SQLite database {self._db_path}: {exc}",
                code="sqlite_zoom_read_failed",
                context={"db_path": str(self._db_path)},
                retryable=True,
            ) from exc
        finally:
            if ro_conn is not None:
                ro_conn.close()
