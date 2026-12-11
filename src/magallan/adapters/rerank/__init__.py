"""Reranking adapters implementing the Magallan Reranker Protocol port."""

from magallan.adapters.rerank.flashrank_adapter import (
    FlashRankAdapter,
    RankerBackend,
    clear_shared_rerankers,
    get_shared_reranker,
)

__all__ = [
    "FlashRankAdapter",
    "RankerBackend",
    "clear_shared_rerankers",
    "get_shared_reranker",
]
