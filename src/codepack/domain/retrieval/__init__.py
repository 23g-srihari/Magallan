"""Pure retrieval quantization, text formatting, and scoring utilities for CodePack."""

from codepack.domain.retrieval.embedding_text import (
    DEFAULT_SYMBOL_TEXT_MAX_CHARS,
    MIN_SYMBOL_TEXT_MAX_CHARS,
    format_query_embedding_text,
    format_symbol_embedding_text,
    sanitize_embedding_text,
)
from codepack.domain.retrieval.quantization import (
    clamp_cosine_similarity,
    pack_bit_vector,
    pack_int8_vector,
    quantize_float_vector,
    validate_and_normalize_vector,
)

__all__ = [
    "DEFAULT_SYMBOL_TEXT_MAX_CHARS",
    "MIN_SYMBOL_TEXT_MAX_CHARS",
    "clamp_cosine_similarity",
    "format_query_embedding_text",
    "format_symbol_embedding_text",
    "pack_bit_vector",
    "pack_int8_vector",
    "quantize_float_vector",
    "sanitize_embedding_text",
    "validate_and_normalize_vector",
]
