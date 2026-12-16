"""Bounded multi-core Phase 1 AST parsing, batched SQLite writes, and deletion pruning."""

import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from magallan.adapters.filesystem import preflight_scan_workspace
from magallan.config import MagallanSettings
from magallan.domain.contracts import ParsedFile
from magallan.domain.indexing import (
    DEFAULT_PHASE1_BATCH_SIZE,
    MAX_PHASE1_WORKERS,
    PHASE1_SSD_BUFFER_BYTES,
    CheckpointStatus,
    IndexingCheckpoint,
    IndexingProgress,
    ScannedFileCandidate,
    SsdGuardResult,
    WorkspaceScanResult,
    check_ssd_free_space,
    compute_phase1_worker_count,
    estimate_indexing_plan,
    pause_checkpoint,
)
from magallan.domain.tokenization import compute_file_hash
from magallan.errors import MagallanError
from magallan.ports import CheckpointStore, CodeParser, IndexStore, WorkspaceScanner


@dataclass(frozen=True, slots=True)
class Phase1Context:
    """Bundled dependencies and knobs for bounded multi-core Phase 1 file sync."""

    workspace_root: Path
    parser: CodeParser
    store: IndexStore
    checkpoints: CheckpointStore
    clock: Callable[[], datetime]
    pause_requested: Callable[[], bool] | None
    on_progress: Callable[[IndexingProgress], None] | None
    workers: int | None = None
    batch_size: int = DEFAULT_PHASE1_BATCH_SIZE


def guard_ssd_and_scan(
    workspace_root: Path,
    settings: MagallanSettings,
    scanner: WorkspaceScanner,
    free_bytes: int,
    *,
    has_custom_scanner: bool,
) -> tuple[WorkspaceScanResult, SsdGuardResult, int]:
    """Run sub-second preflight SSD guard before executing a full workspace scan."""
    if has_custom_scanner:
        scan_result = scanner.scan()
        est_files = len(scan_result.candidates)
        source_bytes = sum(cand.size_bytes for cand in scan_result.candidates)
    else:
        preflight = preflight_scan_workspace(workspace_root, settings=settings)
        est_files = preflight.total_files
        source_bytes = preflight.total_source_bytes
        scan_result = WorkspaceScanResult()
    est = estimate_indexing_plan(
        est_files, total_source_bytes=source_bytes, cpu_cores=os.cpu_count()
    )
    ssd = check_ssd_free_space(
        free_bytes, est.estimated_phase1_bytes, buffer_bytes=PHASE1_SSD_BUFFER_BYTES
    )
    if not ssd.allowed:
        return scan_result, ssd, est_files
    if not has_custom_scanner:
        scan_result = scanner.scan()
    return scan_result, ssd, len(scan_result.candidates)


def prune_deleted_files(
    store: IndexStore,
    candidates: tuple[ScannedFileCandidate, ...],
) -> int:
    """Delete any previously indexed files no longer discovered on disk."""
    scanned_paths = {cand.relative_path for cand in candidates}
    deleted = 0
    for stale_path in sorted(store.list_indexed_files() - scanned_paths):
        if store.delete_file(stale_path):
            deleted += 1
    return deleted


def file_bytes_hash(raw_bytes: bytes) -> str:
    """Compute SHA-256 content hash matching TreeSitterCodeParser file_hash."""
    return compute_file_hash(raw_bytes)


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


def _parse_candidate_readonly(
    ctx: Phase1Context,
    cand: ScannedFileCandidate,
    existing_hash: str | None,
) -> tuple[str, str, ParsedFile | None]:
    abs_path = ctx.workspace_root / cand.relative_path
    try:
        raw_bytes = abs_path.read_bytes()
    except OSError as exc:
        return "failed", f"{cand.relative_path}: {exc}", None
    if existing_hash is not None and existing_hash == file_bytes_hash(raw_bytes):
        return "skipped", "", None
    try:
        parsed_file = ctx.parser.parse_file(cand.relative_path, raw_bytes, ctx.clock())
        return "parsed", "", parsed_file
    except (MagallanError, OSError) as exc:
        return "failed", f"{cand.relative_path}: {exc}", None


def _parse_chunk_ordered(
    ctx: Phase1Context,
    chunk: tuple[ScannedFileCandidate, ...],
    existing_hashes: dict[str, str],
    pool: ThreadPoolExecutor | None,
) -> list[tuple[str, str, ParsedFile | None]]:
    if pool is None:
        return [
            _parse_candidate_readonly(ctx, cand, existing_hashes.get(cand.relative_path))
            for cand in chunk
        ]
    futures = [
        pool.submit(_parse_candidate_readonly, ctx, cand, existing_hashes.get(cand.relative_path))
        for cand in chunk
    ]
    return [future.result() for future in futures]


def _resolve_workers(ctx: Phase1Context, total_candidates: int) -> int:
    if ctx.workers is not None:
        return max(1, min(MAX_PHASE1_WORKERS, ctx.workers))
    return compute_phase1_worker_count(os.cpu_count(), total_candidates)


def _sync_with_pool(
    ctx: Phase1Context,
    candidates: tuple[ScannedFileCandidate, ...],
    checkpoint: IndexingCheckpoint,
    pool: ThreadPoolExecutor | None,
) -> tuple[int, int, int, IndexingCheckpoint, bool, list[str]]:
    parsed, skipped, failed = 0, 0, 0
    diagnostics: list[str] = []
    active = checkpoint
    started = time.monotonic()
    total = len(candidates)
    step = max(1, ctx.batch_size)
    existing_hashes = ctx.store.get_file_hashes_map()
    for start in range(0, total, step):
        if is_pause_signaled(ctx.checkpoints, ctx.pause_requested):
            paused_cp = pause_checkpoint(active, updated_at=ctx.clock(), note="paused by user")
            ctx.checkpoints.save_checkpoint(paused_cp)
            return parsed, skipped, failed, paused_cp, True, diagnostics
        chunk = candidates[start : start + step]
        outcomes = _parse_chunk_ordered(ctx, chunk, existing_hashes, pool)
        parsed_batch = [item_pf for _, _, item_pf in outcomes if item_pf is not None]
        if parsed_batch:
            ctx.store.upsert_parsed_files_batch(parsed_batch)
        for status, note, _ in outcomes:
            if status == "parsed":
                parsed += 1
            elif status == "skipped":
                skipped += 1
            else:
                failed += 1
                diagnostics.append(note)
        active = active.model_copy(
            update={
                "phase": 1,
                "last_file_path": chunk[-1].relative_path,
                "processed_files": min(total, start + len(chunk)),
                "updated_at": ctx.clock(),
            }
        )
        ctx.checkpoints.save_checkpoint(active)
        emit_phase1_progress(ctx.on_progress, active, total, started)
    return parsed, skipped, failed, active, False, diagnostics


def run_phase1_sync(
    ctx: Phase1Context,
    candidates: tuple[ScannedFileCandidate, ...],
    checkpoint: IndexingCheckpoint,
) -> tuple[int, int, int, IndexingCheckpoint, bool, list[str]]:
    """Sync Phase 1 candidates in bounded A-to-Z batches using safe CPU worker threads."""
    worker_count = _resolve_workers(ctx, len(candidates))
    if worker_count <= 1 or not candidates:
        return _sync_with_pool(ctx, candidates, checkpoint, None)
    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        return _sync_with_pool(ctx, candidates, checkpoint, pool)
