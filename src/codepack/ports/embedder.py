"""Abstract Protocol boundary for memory-capped dense text embedding adapters."""

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from codepack.domain.contracts import SymbolChunk, SymbolVectorInput


@runtime_checkable
class Embedder(Protocol):
    """Port governing lazy model loading and batch embedding of symbols and search queries."""

    @property
    def model_name(self) -> str: ...

    @property
    def embedding_dim(self) -> int: ...

    def embed_symbols(self, symbols: Sequence[SymbolChunk]) -> tuple[SymbolVectorInput, ...]: ...

    def embed_query(self, query: str) -> tuple[float, ...]: ...

    def is_loaded(self) -> bool: ...

    def close(self) -> None: ...
