"""Exact Rust-backed tiktoken adapter implementing TokenCounter without special-token traps."""

from functools import lru_cache

import tiktoken

from codepack.config import DEFAULT_TOKEN_ENCODING, TokenizationError
from codepack.domain.contracts import require_strict_int

MAX_CACHED_ENCODINGS = 4


@lru_cache(maxsize=MAX_CACHED_ENCODINGS)
def _load_cached_encoding(encoding_name: str) -> tiktoken.Encoding:
    try:
        return tiktoken.get_encoding(encoding_name)
    except (ValueError, KeyError, OSError) as exc:
        raise TokenizationError(
            f"Unable to load tiktoken encoding {encoding_name!r}: {exc}"
        ) from exc


def _decode_valid_utf8(encoding: tiktoken.Encoding, token_ids: list[int]) -> str:
    return encoding.decode_bytes(token_ids).decode("utf-8", errors="ignore")


class TiktokenCounter:
    """Tiktoken-backed TokenCounter safe on special-token literals and multi-byte UTF-8 cuts."""

    def __init__(self, encoding_name: str = DEFAULT_TOKEN_ENCODING) -> None:
        if not isinstance(encoding_name, str):
            raise TokenizationError("Token encoding name must be a string.")
        cleaned_name = encoding_name.strip()
        if not cleaned_name:
            raise TokenizationError("Token encoding name must not be blank.")
        self._encoding_name = cleaned_name
        self._encoding = _load_cached_encoding(self._encoding_name)

    @property
    def encoding_name(self) -> str:
        return self._encoding_name

    def count_tokens(self, raw_text: str) -> int:
        if not isinstance(raw_text, str):
            raise TokenizationError("raw_text must be a string.")
        if not raw_text:
            return 0
        return len(self._encoding.encode_ordinary(raw_text))

    def truncate_to_tokens(self, raw_text: str, max_tokens: int) -> str:
        if not isinstance(raw_text, str):
            raise TokenizationError("raw_text must be a string.")
        budget = require_strict_int(max_tokens, "max_tokens", minimum=0)
        if budget == 0 or not raw_text:
            return ""
        token_ids = self._encoding.encode_ordinary(raw_text)
        if len(token_ids) <= budget:
            return raw_text
        kept_ids = token_ids[:budget]
        decoded = _decode_valid_utf8(self._encoding, kept_ids)
        while kept_ids and len(self._encoding.encode_ordinary(decoded)) > budget:
            kept_ids.pop()
            decoded = _decode_valid_utf8(self._encoding, kept_ids)
        return decoded
