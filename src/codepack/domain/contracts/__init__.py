"""Public immutable domain contracts for CodePack."""

from codepack.domain.contracts.base import (
    CodePackContract,
    EdgeKind,
    SymbolKind,
    normalize_repo_path,
)
from codepack.domain.contracts.models import (
    DependencyEdge,
    FileSkeleton,
    IndexHealth,
    PackedContext,
    SearchHit,
    SymbolChunk,
    build_symbol_id,
)

__all__ = [
    "CodePackContract",
    "DependencyEdge",
    "EdgeKind",
    "FileSkeleton",
    "IndexHealth",
    "PackedContext",
    "SearchHit",
    "SymbolChunk",
    "SymbolKind",
    "build_symbol_id",
    "normalize_repo_path",
]
