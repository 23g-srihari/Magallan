"""Safe 1-word GPU execution provider probe with silent CPU fallback."""

import gc
import os
from collections.abc import Sequence

import onnxruntime

from magallan.adapters.embeddings.fastembed_adapter import (
    CPU_PROVIDER,
    FastEmbedAdapter,
    ModelFactory,
)
from magallan.config import MagallanSettings, load_settings
from magallan.domain.contracts import MagallanContract
from magallan.domain.indexing import compute_saturated_onnx_threads

GPU_PROVIDER_PRIORITY: tuple[str, ...] = (
    "CUDAExecutionProvider",
    "CoreMLExecutionProvider",
    "DmlExecutionProvider",
)
GPU_DEFAULT_BATCH_SIZE = 32
PROBE_WORD = "probe"


class GpuProbeResult(MagallanContract):
    """Resolved ONNX execution provider, safe batch size, and CPU thread count."""

    provider: str = CPU_PROVIDER
    batch_size: int
    cpu_threads: int
    is_gpu: bool = False
    fallback_reason: str = ""


def detect_gpu_provider_candidates() -> tuple[str, ...]:
    """Return available GPU ONNX providers in priority order without raising on errors."""
    try:
        available = set(onnxruntime.get_available_providers())
    except Exception:
        return ()
    return tuple(name for name in GPU_PROVIDER_PRIORITY if name in available)


def probe_gpu_execution_provider(
    settings: MagallanSettings | None = None,
    *,
    available_providers: Sequence[str] | None = None,
    model_factory: ModelFactory | None = None,
) -> GpuProbeResult:
    """Test a 1-word GPU embed probe and silently fall back to CPU on any error."""
    effective = settings or load_settings()
    cpu_threads = compute_saturated_onnx_threads(os.cpu_count())
    if available_providers is None:
        gpu_candidates = detect_gpu_provider_candidates()
    else:
        avail_set = set(available_providers)
        gpu_candidates = tuple(name for name in GPU_PROVIDER_PRIORITY if name in avail_set)
    if not gpu_candidates:
        return GpuProbeResult(
            provider=CPU_PROVIDER,
            batch_size=effective.embedding_batch_size,
            cpu_threads=cpu_threads,
            is_gpu=False,
            fallback_reason="No GPU execution provider detected.",
        )
    chosen_gpu = gpu_candidates[0]
    probe_settings = effective.model_copy(update={"embedding_batch_size": GPU_DEFAULT_BATCH_SIZE})
    adapter = FastEmbedAdapter(
        settings=probe_settings,
        model_factory=model_factory,
        providers=(chosen_gpu, CPU_PROVIDER),
    )
    try:
        adapter.embed_query(PROBE_WORD)
        return GpuProbeResult(
            provider=chosen_gpu,
            batch_size=GPU_DEFAULT_BATCH_SIZE,
            cpu_threads=cpu_threads,
            is_gpu=True,
        )
    except Exception as exc:
        return GpuProbeResult(
            provider=CPU_PROVIDER,
            batch_size=effective.embedding_batch_size,
            cpu_threads=cpu_threads,
            is_gpu=False,
            fallback_reason=f"GPU probe failed on {chosen_gpu}: {exc}",
        )
    finally:
        adapter.close()
        gc.collect()
