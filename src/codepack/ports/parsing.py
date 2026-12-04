"""Abstract protocol and immutable output contract for AST code parsers."""

from datetime import datetime
from typing import Protocol, runtime_checkable

from pydantic import Field

from codepack.domain.contracts import CodePackContract, DependencyEdge, FileSkeleton, SymbolChunk


class ParsedFile(CodePackContract):
    """Immutable single-file AST parse output containing skeleton, symbols, and edges."""

    file_skeleton: FileSkeleton
    symbols: tuple[SymbolChunk, ...] = ()
    edges: tuple[DependencyEdge, ...] = ()
    parse_errors: int = Field(strict=True, ge=0, default=0)
    is_partial: bool = False


@runtime_checkable
class CodeParser(Protocol):
    """Port defining language discovery and deterministic single-file AST parsing."""

    def supported_languages(self) -> frozenset[str]: ...

    def parse_file(
        self,
        file_path: str,
        source_bytes: bytes,
        indexed_at: datetime,
    ) -> ParsedFile: ...
