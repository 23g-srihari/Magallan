"""Pure code-aware tokenization, line-shift hashing, and fast estimation primitives."""

from magallan.domain.tokenization.estimator import (
    DEFAULT_CHARS_PER_TOKEN,
    FastTokenEstimator,
    estimate_tokens_fast,
)
from magallan.domain.tokenization.hashing import (
    compute_file_hash,
    compute_symbol_hash,
    normalize_code_block,
)
from magallan.domain.tokenization.identifiers import split_identifier, tokenize_code_text

__all__ = [
    "DEFAULT_CHARS_PER_TOKEN",
    "FastTokenEstimator",
    "compute_file_hash",
    "compute_symbol_hash",
    "estimate_tokens_fast",
    "normalize_code_block",
    "split_identifier",
    "tokenize_code_text",
]
