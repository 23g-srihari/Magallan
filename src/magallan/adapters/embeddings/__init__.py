"""Embedding adapters implementing the Magallan Embedder Protocol port."""

from magallan.adapters.embeddings.fastembed_adapter import (
    FastEmbedAdapter,
    TextEmbeddingBackend,
    clear_shared_embedders,
    get_shared_embedder,
)

__all__ = [
    "FastEmbedAdapter",
    "TextEmbeddingBackend",
    "clear_shared_embedders",
    "get_shared_embedder",
]
