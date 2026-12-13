"""Abstract Protocol boundary for O(1)-RAM A-to-Z unembedded symbol streaming."""

from typing import Protocol, runtime_checkable

from magallan.domain.contracts import SymbolChunk


@runtime_checkable
class SymbolEmbeddingQueue(Protocol):
    """Port streaming unembedded SymbolChunks in deterministic A-to-Z keyset batches."""

    def count_unembedded_symbols(self) -> int: ...

    def fetch_unembedded_batch(
        self,
        *,
        after_symbol_id: str = "",
        limit: int = 64,
    ) -> tuple[SymbolChunk, ...]: ...
