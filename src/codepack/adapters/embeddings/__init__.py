"""Embedding adapters implementing the CodePack Embedder Protocol port."""

from codepack.adapters.embeddings.fastembed_adapter import (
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
