"""Abstract Protocol boundary for cross-encoder reranking adapters."""

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from magallan.domain.contracts import RerankCandidate, RerankResult


@runtime_checkable
class Reranker(Protocol):
    """Port governing lazy model loading and candidate passage reranking."""

    @property
    def model_name(self) -> str: ...

    @property
    def max_tokens(self) -> int: ...

    def rerank(
        self,
        query: str,
        candidates: Sequence[RerankCandidate],
        top_k: int | None = None,
    ) -> tuple[RerankResult, ...]: ...

    def is_loaded(self) -> bool: ...

    def close(self) -> None: ...
