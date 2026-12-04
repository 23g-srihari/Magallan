"""Zero-dependency fast token estimator and character-budget guard for pure domain logic."""

import math

DEFAULT_CHARS_PER_TOKEN = 4


def _validate_max_tokens(max_tokens: int) -> int:
    if isinstance(max_tokens, bool) or max_tokens < 0:
        raise ValueError("max_tokens must be a non-negative integer.")
    return max_tokens


def estimate_tokens_fast(
    raw_text: str,
    chars_per_token: int = DEFAULT_CHARS_PER_TOKEN,
) -> int:
    """Estimate token count using a fast ceiling character ratio with 0 for empty text."""
    if isinstance(chars_per_token, bool) or chars_per_token < 1:
        raise ValueError("chars_per_token must be an integer >= 1.")
    if not raw_text:
        return 0
    return math.ceil(len(raw_text) / chars_per_token)


class FastTokenEstimator:
    """Pure-Python TokenCounter fallback and O(1) pre-filter for domain hot paths."""

    def __init__(self, chars_per_token: int = DEFAULT_CHARS_PER_TOKEN) -> None:
        if isinstance(chars_per_token, bool) or chars_per_token < 1:
            raise ValueError("chars_per_token must be an integer >= 1.")
        self._chars_per_token = chars_per_token

    def count_tokens(self, raw_text: str) -> int:
        return estimate_tokens_fast(raw_text, self._chars_per_token)

    def truncate_to_tokens(self, raw_text: str, max_tokens: int) -> str:
        budget = _validate_max_tokens(max_tokens)
        if budget == 0 or not raw_text:
            return ""
        max_chars = budget * self._chars_per_token
        if len(raw_text) <= max_chars:
            return raw_text
        return raw_text[:max_chars]
