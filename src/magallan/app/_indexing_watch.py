"""Incremental sub-second path sync and live watch orchestration helpers."""

import gc
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from magallan.adapters.embeddings import (
    FastEmbedAdapter,
    GpuProbeResult,
    probe_gpu_execution_provider,
)
from magallan.adapters.filesystem import filter_watchable_paths
from magallan.app._indexing_phase2 import EmbedderFactory, collect_calls_hints_for_batch
from magallan.config import MagallanSettings
from magallan.domain.contracts import SymbolChunk
from magallan.domain.indexing import IncrementalSyncResult, IndexingMode
from magallan.domain.parsing import detect_language
from magallan.domain.tokenization import compute_file_hash
from magallan.errors import MagallanError
from magallan.ports import CodeParser, IndexStore, VectorIndex


@dataclass(frozen=True, slots=True)
class SyncContext:
    """Bundled dependencies needed for incremental changed-path syncing."""

    workspace_root: Path
    settings: MagallanSettings
    parser: CodeParser
    store: IndexStore
    vectors: VectorIndex
    embedder_factory: EmbedderFactory | None
    clock: Callable[[], datetime]


def sync_changed_workspace_paths(
    ctx: SyncContext,
    raw_paths: Sequence[str],
    *,
    embed_changes: bool = False,
) -> IncrementalSyncResult:
    """Incrementally sync modified, added, and deleted paths in sub-second batches."""
    ctx.store.bootstrap()
    filtered = filter_watchable_paths(ctx.workspace_root, raw_paths)
    if not filtered:
        return IncrementalSyncResult()
    parsed, skipped, deleted, failed = 0, 0, 0, 0
    diagnostics: list[str] = []
    pending_embed: list[SymbolChunk] = []
    for rel_path in filtered:
        outcome, note, sym_batch = _sync_one_path(ctx, rel_path, embed_changes=embed_changes)
        if outcome == "parsed":
            parsed += 1
            pending_embed.extend(sym_batch)
        elif outcome == "skipped":
            skipped += 1
        elif outcome == "deleted":
            deleted += 1
        else:
            failed += 1
            diagnostics.append(note)
    embedded_count = 0
    if embed_changes and pending_embed:
        embedded_count, embed_err = _embed_changed_symbols(ctx, pending_embed)
        if embed_err:
            diagnostics.append(embed_err)
    return IncrementalSyncResult(
        processed_paths=len(filtered),
        parsed_files=parsed,
        skipped_unchanged_files=skipped,
        deleted_files=deleted,
        failed_files=failed,
        embedded_symbols=embedded_count,
        diagnostics=tuple(diagnostics),
    )


def _read_sync_bytes(
    abs_path: Path, rel_path: str, max_file_bytes: int
) -> tuple[bytes | None, str, str]:
    try:
        if abs_path.stat().st_size > max_file_bytes:
            return None, "skipped", ""
        raw_bytes = abs_path.read_bytes()
    except OSError as exc:
        return None, "failed", f"{rel_path}: {exc}"
    if b"\x00" in raw_bytes[:2048]:
        return None, "deleted", ""
    head_text = raw_bytes[:2048].decode("utf-8", errors="ignore")
    if detect_language(rel_path, head_text) is None:
        return None, "skipped", ""
    return raw_bytes, "", ""


def _sync_one_path(
    ctx: SyncContext,
    rel_path: str,
    *,
    embed_changes: bool,
) -> tuple[str, str, tuple[SymbolChunk, ...]]:
    abs_path = ctx.workspace_root / rel_path
    if not abs_path.exists():
        removed = ctx.store.delete_file(rel_path)
        return ("deleted" if removed else "skipped"), "", ()
    raw_bytes, pre_outcome, pre_note = _read_sync_bytes(
        abs_path, rel_path, ctx.settings.max_file_bytes
    )
    if raw_bytes is None:
        if pre_outcome == "deleted":
            ctx.store.delete_file(rel_path)
        return pre_outcome, pre_note, ()
    existing = ctx.store.get_file_skeleton(rel_path)
    if existing is not None and existing.file_hash == compute_file_hash(raw_bytes):
        return "skipped", "", ()
    try:
        parsed_file = ctx.parser.parse_file(rel_path, raw_bytes, ctx.clock())
        sync_result = ctx.store.upsert_parsed_file(parsed_file)
    except (MagallanError, OSError) as exc:
        return "failed", f"{rel_path}: {exc}", ()
    queued_set = set(sync_result.embedding_queue_ids) if embed_changes else set()
    to_embed = tuple(sym for sym in parsed_file.symbols if sym.symbol_id in queued_set)
    return "parsed", "", to_embed


def _embed_changed_symbols(
    ctx: SyncContext,
    symbols: Sequence[SymbolChunk],
) -> tuple[int, str]:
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
        else FastEmbedAdapter(
            settings=ctx.settings.model_copy(
                update={
                    "embedding_batch_size": probe.batch_size,
                    "onnx_threads": probe.cpu_threads
                    if not probe.is_gpu
                    else ctx.settings.onnx_threads,
                }
            ),
            providers=(probe.provider, "CPUExecutionProvider") if probe.is_gpu else None,
        )
    )
    try:
        hints = collect_calls_hints_for_batch(ctx.store, symbols)
        vecs = (
            embedder.embed_symbols(symbols, calls_hints_by_symbol_id=hints)
            if isinstance(embedder, FastEmbedAdapter)
            else embedder.embed_symbols(symbols)
        )
        ctx.vectors.upsert_vectors(vecs)
        return len(vecs), ""
    except MagallanError as exc:
        return 0, exc.message
    finally:
        embedder.close()
        gc.collect()


def resolve_embed_flag(mode: IndexingMode) -> bool:
    """Return True when live watch updates should also embed changed symbols."""
    return mode == IndexingMode.SHORT_CARD_AI
