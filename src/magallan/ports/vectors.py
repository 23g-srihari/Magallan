"""Abstract Protocol boundary for two-pass quantized semantic vector storage and search."""

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from magallan.domain.contracts import SymbolVectorInput, VectorSearchHit


@runtime_checkable
class VectorIndex(Protocol):
    """Port governing quantized vector persistence and two-pass coarse-to-fine similarity search."""

    def upsert_vectors(self, records: Sequence[SymbolVectorInput]) -> int: ...

    def delete_vectors(self, symbol_ids: Sequence[str]) -> int: ...

    def search_vectors(
        self,
        query_vector: Sequence[float],
        limit: int = 20,
    ) -> tuple[VectorSearchHit, ...]: ...

    def count_embedded_vectors(self) -> int: ...

    def list_unembedded_symbol_ids(self, limit: int = 100) -> tuple[str, ...]: ...

    def filter_unembedded_ids(self, symbol_ids: Sequence[str]) -> frozenset[str]: ...

    def close(self) -> None: ...
