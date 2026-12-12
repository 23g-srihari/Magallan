"""Pure retrieval quantization, text formatting, fusion, and scoring utilities for Magallan."""

from magallan.domain.retrieval.embedding_text import (
    DEFAULT_SYMBOL_TEXT_MAX_CHARS,
    MIN_SYMBOL_TEXT_MAX_CHARS,
    format_query_embedding_text,
    format_symbol_embedding_text,
    sanitize_embedding_text,
)
from magallan.domain.retrieval.hybrid_ranker import (
    HybridCandidateScore,
    QueryMatchTerms,
    analyze_query_terms,
    apply_partial_index_fairness,
    finalize_hybrid_hits,
    fuse_hybrid_candidates,
)
from magallan.domain.retrieval.quantization import (
    clamp_cosine_similarity,
    pack_bit_vector,
    pack_int8_vector,
    quantize_float_vector,
    validate_and_normalize_vector,
)
from magallan.domain.retrieval.rerank_text import (
    DEFAULT_RERANK_TEXT_MAX_CHARS,
    MIN_RERANK_TEXT_MAX_CHARS,
    build_ranked_results,
    prepare_rerank_candidates,
    validate_rerank_query,
)

__all__ = [
    "DEFAULT_RERANK_TEXT_MAX_CHARS",
    "DEFAULT_SYMBOL_TEXT_MAX_CHARS",
    "MIN_RERANK_TEXT_MAX_CHARS",
    "MIN_SYMBOL_TEXT_MAX_CHARS",
    "HybridCandidateScore",
    "QueryMatchTerms",
    "analyze_query_terms",
    "apply_partial_index_fairness",
    "build_ranked_results",
    "clamp_cosine_similarity",
    "finalize_hybrid_hits",
    "format_query_embedding_text",
    "format_symbol_embedding_text",
    "fuse_hybrid_candidates",
    "pack_bit_vector",
    "pack_int8_vector",
    "prepare_rerank_candidates",
    "quantize_float_vector",
    "sanitize_embedding_text",
    "validate_and_normalize_vector",
    "validate_rerank_query",
]
