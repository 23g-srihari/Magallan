"""Public immutable domain contracts for Magallan."""

from magallan.domain.contracts.base import (
    EdgeKind,
    IndexStatusReason,
    MagallanContract,
    ResolutionStatus,
    SymbolKind,
    canonical_repo_path,
    normalize_repo_path,
    require_strict_int,
)
from magallan.domain.contracts.models import (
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
from magallan.domain.contracts.parsing import ParsedFile, ParseDiagnostics
from magallan.domain.contracts.retrieval import (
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
    "DependencyEdge",
    "EdgeKind",
    "FileSkeleton",
    "FileSyncResult",
    "FtsSkeletonHit",
    "FtsSymbolHit",
    "IndexHealth",
    "IndexStatusReason",
    "MagallanContract",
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
