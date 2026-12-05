"""Zero-dependency fast token estimator and character-budget guard for pure domain logic."""

import math

from codepack.domain.contracts import require_strict_int

DEFAULT_CHARS_PER_TOKEN = 4


def estimate_tokens_fast(
    raw_text: str,
    chars_per_token: int = DEFAULT_CHARS_PER_TOKEN,
) -> int:
    """Estimate token count using a fast ceiling character ratio with 0 for empty text."""
    if not isinstance(raw_text, str):
        raise ValueError("raw_text must be a string.")
    ratio = require_strict_int(chars_per_token, "chars_per_token", minimum=1)
    if not raw_text:
        return 0
    return math.ceil(len(raw_text) / ratio)


class FastTokenEstimator:
    """Pure-Python TokenCounter fallback and O(1) pre-filter for domain hot paths."""

    def __init__(self, chars_per_token: int = DEFAULT_CHARS_PER_TOKEN) -> None:
        self._chars_per_token = require_strict_int(chars_per_token, "chars_per_token", minimum=1)

    def count_tokens(self, raw_text: str) -> int:
        return estimate_tokens_fast(raw_text, self._chars_per_token)

    def truncate_to_tokens(self, raw_text: str, max_tokens: int) -> str:
        if not isinstance(raw_text, str):
            raise ValueError("raw_text must be a string.")
        budget = require_strict_int(max_tokens, "max_tokens", minimum=0)
        if budget == 0 or not raw_text:
            return ""
        max_chars = budget * self._chars_per_token
        if len(raw_text) <= max_chars:
            return raw_text
        return raw_text[:max_chars]
