"""Public immutable domain contracts for CodePack."""

from codepack.domain.contracts.base import (
    CodePackContract,
    EdgeKind,
    IndexStatusReason,
    ResolutionStatus,
    SymbolKind,
    canonical_repo_path,
    normalize_repo_path,
    require_strict_int,
)
from codepack.domain.contracts.models import (
    DependencyEdge,
    FileSkeleton,
    FileSyncResult,
    IndexHealth,
    PackedContext,
    SearchHit,
    SymbolChunk,
    build_symbol_id,
    build_symbol_key,
)
from codepack.domain.contracts.parsing import ParsedFile, ParseDiagnostics
from codepack.domain.contracts.retrieval import (
    CodeLocation,
    FtsSkeletonHit,
    FtsSymbolHit,
    QuantizedVectorPair,
    RerankCandidate,
    RerankResult,
    SymbolVectorInput,
    VectorSearchHit,
)

__all__ = [
    "CodeLocation",
    "CodePackContract",
    "DependencyEdge",
    "EdgeKind",
    "FileSkeleton",
    "FileSyncResult",
    "FtsSkeletonHit",
    "FtsSymbolHit",
    "IndexHealth",
    "IndexStatusReason",
    "PackedContext",
    "ParseDiagnostics",
    "ParsedFile",
    "QuantizedVectorPair",
    "RerankCandidate",
    "RerankResult",
    "ResolutionStatus",
    "SearchHit",
    "SymbolChunk",
    "SymbolKind",
    "SymbolVectorInput",
    "VectorSearchHit",
    "build_symbol_id",
    "build_symbol_key",
    "canonical_repo_path",
    "normalize_repo_path",
    "require_strict_int",
]
