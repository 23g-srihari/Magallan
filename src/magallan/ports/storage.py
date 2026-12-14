"""Abstract Protocol boundary for local index database lifecycle and file sync."""

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from magallan.domain.contracts import (
    CodeLocation,
    DependencyEdge,
    FileSkeleton,
    FileSyncResult,
    FtsSkeletonHit,
    FtsSymbolHit,
    IndexHealth,
    ParsedFile,
    SymbolChunk,
)


@runtime_checkable
class IndexStore(Protocol):
    """Port governing database lifecycle, health checks, atomic sync, and FTS search."""

    def bootstrap(self) -> IndexHealth: ...

    def health(self) -> IndexHealth: ...

    def upsert_parsed_file(self, parsed_file: ParsedFile) -> FileSyncResult: ...

    def upsert_parsed_files_batch(
        self, parsed_files: Sequence[ParsedFile]
    ) -> tuple[FileSyncResult, ...]: ...

    def get_file_hashes_map(self) -> dict[str, str]: ...

    def delete_file(self, file_path: str) -> bool: ...

    def get_file_skeleton(self, file_path: str) -> FileSkeleton | None: ...

    def get_file_symbols(self, file_path: str) -> tuple[SymbolChunk, ...]: ...

    def get_symbols_by_ids(self, symbol_ids: Sequence[str]) -> dict[str, SymbolChunk]: ...

    def get_file_edges(self, file_path: str) -> tuple[DependencyEdge, ...]: ...

    def list_indexed_files(self) -> frozenset[str]: ...

    def search_symbols_fts(self, query: str, limit: int = 20) -> tuple[FtsSymbolHit, ...]: ...

    def search_skeletons_fts(self, query: str, limit: int = 20) -> tuple[FtsSkeletonHit, ...]: ...

    def find_code_locations(self, query: str, limit: int = 50) -> tuple[CodeLocation, ...]: ...

    def close(self) -> None: ...
