"""Abstract Protocol interface for deterministic AST code parsers."""

from datetime import datetime
from typing import Protocol, runtime_checkable

from codepack.domain.contracts import ParsedFile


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
