"""Protocol ports for Step 6.2 structural zoom queries and git change inspection."""

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from magallan.domain.contracts import DependencyEdge, EdgeKind, SymbolChunk
from magallan.domain.zoom.contracts import (
    FolderSummaryInput,
    GitChangesSnapshot,
    OverviewSummaryInput,
)


@runtime_checkable
class ZoomIndexReader(Protocol):
    """Read-only structural, symbol, and graph query port for Step 6.2 zoom views."""

    def fetch_repo_overview_data(self, *, max_folders: int = 16) -> OverviewSummaryInput: ...

    def fetch_folder_overview_data(
        self, folder_path: str, *, max_items: int = 16
    ) -> FolderSummaryInput: ...

    def lookup_symbols(self, identifier: str, *, limit: int = 25) -> tuple[SymbolChunk, ...]: ...

    def fetch_symbol_parts(self, base_symbol_id: str) -> tuple[SymbolChunk, ...]: ...

    def fetch_outgoing_edges(
        self,
        *,
        source_files: Sequence[str] = (),
        source_symbols: Sequence[str] = (),
        limit: int = 100,
    ) -> tuple[DependencyEdge, ...]: ...

    def fetch_incoming_edges(
        self,
        *,
        target_names: Sequence[str] = (),
        target_files: Sequence[str] = (),
        limit: int = 100,
    ) -> tuple[DependencyEdge, ...]: ...

    def fetch_edges_by_kind(
        self,
        *,
        kinds: Sequence[EdgeKind],
        target_names: Sequence[str] = (),
        target_files: Sequence[str] = (),
        limit: int = 100,
    ) -> tuple[DependencyEdge, ...]: ...

    def fetch_symbols_at_lines(
        self,
        file_path: str,
        line_spans: Sequence[tuple[int, int]],
        *,
        limit: int = 25,
    ) -> tuple[SymbolChunk, ...]: ...


@runtime_checkable
class GitChangeReader(Protocol):
    """Port for reading uncommitted or commit-range git changes safely."""

    def read_changes(
        self,
        since: str | None = None,
        *,
        fallback_to_last_commit: bool = False,
    ) -> GitChangesSnapshot: ...
