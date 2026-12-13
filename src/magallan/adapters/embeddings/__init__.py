"""Embedding adapters implementing the Magallan Embedder Protocol port."""

from magallan.adapters.embeddings.fastembed_adapter import (
    FastEmbedAdapter,
    TextEmbeddingBackend,
    clear_shared_embedders,
    get_shared_embedder,
)
from magallan.adapters.embeddings.gpu_probe import (
    GpuProbeResult,
    detect_gpu_provider_candidates,
    probe_gpu_execution_provider,
)

__all__ = [
    "FastEmbedAdapter",
    "GpuProbeResult",
    "TextEmbeddingBackend",
    "clear_shared_embedders",
    "detect_gpu_provider_candidates",
    "get_shared_embedder",
    "probe_gpu_execution_provider",
]
