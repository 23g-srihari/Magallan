"""Abstract Protocol boundary for local index database lifecycle and file sync."""

from typing import Protocol, runtime_checkable

from codepack.domain.contracts import (
    DependencyEdge,
    FileSkeleton,
    FileSyncResult,
    IndexHealth,
    ParsedFile,
    SymbolChunk,
)


@runtime_checkable
class IndexStore(Protocol):
    """Port governing database lifecycle, health checks, and atomic file sync."""

    def bootstrap(self) -> IndexHealth: ...

    def health(self) -> IndexHealth: ...

    def upsert_parsed_file(self, parsed_file: ParsedFile) -> FileSyncResult: ...

    def delete_file(self, file_path: str) -> bool: ...

    def get_file_skeleton(self, file_path: str) -> FileSkeleton | None: ...

    def get_file_symbols(self, file_path: str) -> tuple[SymbolChunk, ...]: ...

    def get_file_edges(self, file_path: str) -> tuple[DependencyEdge, ...]: ...

    def list_indexed_files(self) -> frozenset[str]: ...

    def close(self) -> None: ...
