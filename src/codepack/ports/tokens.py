"""Abstract protocol for exact LLM token counting and budget truncation."""

from typing import Protocol, runtime_checkable


@runtime_checkable
class TokenCounter(Protocol):
    """Port defining exact token measurement and budget-capped text truncation."""

    def count_tokens(self, raw_text: str) -> int: ...

    def truncate_to_tokens(self, raw_text: str, max_tokens: int) -> str: ...
