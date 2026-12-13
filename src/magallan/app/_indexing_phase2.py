"""Phase 2 Short-Card AI vector streaming, Calls-hint enrichment, and shutdown helpers."""

import gc
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from magallan.adapters.embeddings import (
    FastEmbedAdapter,
    GpuProbeResult,
    probe_gpu_execution_provider,
)
from magallan.config import MagallanSettings
from magallan.domain.contracts import EdgeKind, SymbolChunk, SymbolVectorInput
from magallan.domain.indexing import (
    PHASE2_SSD_BUFFER_BYTES,
    CheckpointStatus,
    IndexingCheckpoint,
    IndexingMode,
    IndexingProgress,
    check_ssd_free_space,
    complete_checkpoint,
    estimate_indexing_plan,
    fail_checkpoint,
    pause_checkpoint,
)
from magallan.domain.tokenization import compute_file_hash
from magallan.errors import MagallanError
from magallan.ports import (
    CheckpointStore,
    Embedder,
    IndexStore,
    SymbolEmbeddingQueue,
    VectorIndex,
)

EmbedderFactory = Callable[[MagallanSettings, GpuProbeResult], Embedder]


@dataclass(frozen=True, slots=True)
class Phase2Context:
    """Bundled dependencies and callbacks for streaming Phase 2 embeddings."""

    settings: MagallanSettings
    store: IndexStore
    queue: SymbolEmbeddingQueue
    checkpoints: CheckpointStore
    vector_index: VectorIndex
    embedder_factory: EmbedderFactory | None
    free_bytes_fn: Callable[[], int]
    clock: Callable[[], datetime]
    pause_requested: Callable[[], bool] | None
    on_progress: Callable[[IndexingProgress], None] | None


@dataclass(frozen=True, slots=True)
class Phase2Outcome:
    """Result returned from running or pausing Phase 2 embedding."""

    checkpoint: IndexingCheckpoint
    embedded_count: int
    provider_used: str
    paused: bool
    diagnostics: tuple[str, ...] = ()


def collect_calls_hints_for_batch(
    store: IndexStore,
    batch: Sequence[SymbolChunk],
) -> dict[str, tuple[str, ...]]:
    """Load outgoing CALLS target names per symbol_id from indexed file edges."""
    by_file: dict[str, dict[str, list[str]]] = {}
    for file_path in {sym.file_path for sym in batch}:
        edges = store.get_file_edges(file_path)
        sym_calls: dict[str, list[str]] = {}
        for edge in edges:
            if edge.kind == EdgeKind.CALLS:
                sym_calls.setdefault(edge.source_symbol, []).append(edge.target_name)
        by_file[file_path] = sym_calls
    hints: dict[str, tuple[str, ...]] = {}
    for sym in batch:
        sym_edges = by_file.get(sym.file_path, {})
        names = sym_edges.get(sym.qualified_name) or sym_edges.get(sym.name) or []
        if names:
            hints[sym.symbol_id] = tuple(dict.fromkeys(names))[:6]
    return hints


def _embed_batch_with_optional_hints(
    embedder: Embedder,
    batch: Sequence[SymbolChunk],
    hints_map: Mapping[str, Sequence[str]],
) -> tuple[SymbolVectorInput, ...]:
    if isinstance(embedder, FastEmbedAdapter):
        return embedder.embed_symbols(batch, calls_hints_by_symbol_id=hints_map)
    return embedder.embed_symbols(batch)


def _should_pause(
    checkpoints: CheckpointStore,
    pause_requested: Callable[[], bool] | None,
) -> bool:
    if pause_requested is not None and pause_requested():
        return True
    stored = checkpoints.load_checkpoint()
    return stored is not None and stored.status == CheckpointStatus.PAUSED


def _emit_phase2_progress(
    ctx: Phase2Context,
    active: IndexingCheckpoint,
    started_at: float,
    probe: GpuProbeResult,
) -> None:
    if ctx.on_progress is None:
        return
    processed, total = active.embedded_symbols, active.total_symbols
    elapsed = max(0.001, time.monotonic() - started_at)
    rate = round(processed / elapsed, 2)
    remaining = max(0, total - processed)
    eta = round(remaining / rate, 2) if rate > 0.0 else 0.0
    pct = min(100.0, round((processed / total) * 100.0, 2)) if total > 0 else 100.0
    ctx.on_progress(
        IndexingProgress(
            phase=2,
            mode=IndexingMode.SHORT_CARD_AI,
            processed=processed,
            total=total,
            current_item=active.last_symbol_id,
            items_per_second=rate,
            eta_seconds=eta,
            provider=probe.provider,
            percent=pct,
        )
    )


def _default_embedder(settings: MagallanSettings, probe: GpuProbeResult) -> Embedder:
    tuned = settings.model_copy(
        update={
            "embedding_batch_size": probe.batch_size,
            "onnx_threads": probe.cpu_threads if not probe.is_gpu else settings.onnx_threads,
        }
    )
    providers = (probe.provider, "CPUExecutionProvider") if probe.is_gpu else None
    return FastEmbedAdapter(settings=tuned, providers=providers)


def run_phase2_embeddings(
    ctx: Phase2Context,
    checkpoint: IndexingCheckpoint,
    *,
    vectors_reset: bool = False,
) -> Phase2Outcome:
    """Guard disk space, probe GPU, stream A-to-Z Short-Card batches, and shut down ONNX."""
    pending_total = ctx.queue.count_unembedded_symbols()
    if pending_total == 0:
        done = complete_checkpoint(
            checkpoint.model_copy(update={"phase": 2}), updated_at=ctx.clock()
        )
        ctx.checkpoints.save_checkpoint(done)
        return Phase2Outcome(
            checkpoint=done, embedded_count=0, provider_used="CPUExecutionProvider", paused=False
        )
    est = estimate_indexing_plan(checkpoint.total_files, estimated_symbols=pending_total)
    ssd = check_ssd_free_space(
        ctx.free_bytes_fn(), est.estimated_db_bytes, buffer_bytes=PHASE2_SSD_BUFFER_BYTES
    )
    if not ssd.allowed:
        failed = fail_checkpoint(
            checkpoint.model_copy(update={"phase": 2}), updated_at=ctx.clock(), note=ssd.reason
        )
        ctx.checkpoints.save_checkpoint(failed)
        return Phase2Outcome(
            checkpoint=failed,
            embedded_count=0,
            provider_used="CPUExecutionProvider",
            paused=False,
            diagnostics=(ssd.reason,),
        )
    probe = (
        GpuProbeResult(
            provider="CPUExecutionProvider",
            batch_size=ctx.settings.embedding_batch_size,
            cpu_threads=ctx.settings.onnx_threads,
            is_gpu=False,
        )
        if ctx.embedder_factory is not None
        else probe_gpu_execution_provider(ctx.settings)
    )
    embedder = (
        ctx.embedder_factory(ctx.settings, probe)
        if ctx.embedder_factory is not None
        else _default_embedder(ctx.settings, probe)
    )
    active = checkpoint.model_copy(
        update={"phase": 2, "total_symbols": max(checkpoint.total_symbols, pending_total)}
    )
    return _drain_embedding_batches(ctx, active, embedder, probe, vectors_reset=vectors_reset)


def _fetch_next_batch_wrapping(
    queue: SymbolEmbeddingQueue,
    cursor: str,
    batch_size: int,
) -> tuple[Sequence[SymbolChunk], str]:
    batch = queue.fetch_unembedded_batch(after_symbol_id=cursor, limit=batch_size)
    if batch or not cursor:
        return batch, cursor
    return queue.fetch_unembedded_batch(after_symbol_id="", limit=batch_size), ""


def _drain_embedding_batches(
    ctx: Phase2Context,
    active_init: IndexingCheckpoint,
    embedder: Embedder,
    probe: GpuProbeResult,
    *,
    vectors_reset: bool = False,
) -> Phase2Outcome:
    cursor = active_init.resolve_resume_symbol_cursor(vectors_reset=vectors_reset)
    active = active_init
    embedded_here = 0
    started_at = time.monotonic()
    try:
        while True:
            if _should_pause(ctx.checkpoints, ctx.pause_requested):
                paused_cp = pause_checkpoint(active, updated_at=ctx.clock(), note="paused by user")
                ctx.checkpoints.save_checkpoint(paused_cp)
                return Phase2Outcome(
                    checkpoint=paused_cp,
                    embedded_count=embedded_here,
                    provider_used=probe.provider,
                    paused=True,
                )
            batch, cursor = _fetch_next_batch_wrapping(ctx.queue, cursor, probe.batch_size)
            if not batch:
                break
            hints = collect_calls_hints_for_batch(ctx.store, batch)
            vec_inputs = _embed_batch_with_optional_hints(embedder, batch, hints)
            ctx.vector_index.upsert_vectors(vec_inputs)
            cursor = batch[-1].symbol_id
            embedded_here += len(batch)
            active = active.model_copy(
                update={
                    "last_symbol_id": cursor,
                    "embedded_symbols": active.embedded_symbols + len(batch),
                    "updated_at": ctx.clock(),
                }
            )
            ctx.checkpoints.save_checkpoint(active)
            _emit_phase2_progress(ctx, active, started_at, probe)
        done = complete_checkpoint(active, updated_at=ctx.clock())
        ctx.checkpoints.save_checkpoint(done)
        return Phase2Outcome(
            checkpoint=done,
            embedded_count=embedded_here,
            provider_used=probe.provider,
            paused=False,
        )
    except MagallanError as exc:
        failed = fail_checkpoint(active, updated_at=ctx.clock(), note=exc.message)
        ctx.checkpoints.save_checkpoint(failed)
        return Phase2Outcome(
            checkpoint=failed,
            embedded_count=embedded_here,
            provider_used=probe.provider,
            paused=False,
            diagnostics=(exc.message,),
        )
    finally:
        embedder.close()
        gc.collect()


def is_pause_signaled(
    checkpoints: CheckpointStore,
    pause_requested: Callable[[], bool] | None,
) -> bool:
    """Return True if an in-process stop callback or persisted PAUSED status is set."""
    if pause_requested is not None and pause_requested():
        return True
    stored = checkpoints.load_checkpoint()
    return stored is not None and stored.status == CheckpointStatus.PAUSED


def emit_phase1_progress(
    on_progress: Callable[[IndexingProgress], None] | None,
    active: IndexingCheckpoint,
    total: int,
    started: float,
) -> None:
    """Emit throttled Phase 1 file-sync progress telemetry when a callback is provided."""
    if on_progress is None:
        return
    idx = active.processed_files
    elapsed = max(0.001, time.monotonic() - started)
    rate = round(idx / elapsed, 2)
    eta = round(max(0, total - idx) / rate, 2) if rate > 0.0 else 0.0
    pct = min(100.0, round((idx / total) * 100.0, 2)) if total > 0 else 100.0
    on_progress(
        IndexingProgress(
            phase=1,
            mode=active.mode,
            processed=idx,
            total=total,
            current_item=active.last_file_path,
            items_per_second=rate,
            eta_seconds=eta,
            percent=pct,
        )
    )


def file_bytes_hash(raw_bytes: bytes) -> str:
    """Compute SHA-256 content hash matching TreeSitterCodeParser file_hash."""
    return compute_file_hash(raw_bytes)
