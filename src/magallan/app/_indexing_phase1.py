"""Phase 1 candidate file synchronization and stale deletion pruning helpers."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from magallan.app._indexing_phase2 import (
    emit_phase1_progress,
    file_bytes_hash,
    is_pause_signaled,
)
from magallan.domain.indexing import (
    IndexingCheckpoint,
    IndexingProgress,
    ScannedFileCandidate,
    pause_checkpoint,
)
from magallan.errors import MagallanError
from magallan.ports import CheckpointStore, CodeParser, IndexStore


@dataclass(frozen=True, slots=True)
class Phase1Context:
    """Bundled dependencies and callbacks for Phase 1 AST file synchronization."""

    workspace_root: Path
    parser: CodeParser
    store: IndexStore
    checkpoints: CheckpointStore
    clock: Callable[[], datetime]
    pause_requested: Callable[[], bool] | None
    on_progress: Callable[[IndexingProgress], None] | None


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


def sync_single_candidate(ctx: Phase1Context, cand: ScannedFileCandidate) -> tuple[str, str]:
    """Parse and upsert one candidate file unless its content hash matches SQLite."""
    abs_path = ctx.workspace_root / cand.relative_path
    try:
        raw_bytes = abs_path.read_bytes()
    except OSError as exc:
        return "failed", f"{cand.relative_path}: {exc}"
    existing = ctx.store.get_file_skeleton(cand.relative_path)
    if existing is not None and existing.file_hash == file_bytes_hash(raw_bytes):
        return "skipped", ""
    try:
        parsed_file = ctx.parser.parse_file(cand.relative_path, raw_bytes, ctx.clock())
        ctx.store.upsert_parsed_file(parsed_file)
        return "parsed", ""
    except (MagallanError, OSError) as exc:
        return "failed", f"{cand.relative_path}: {exc}"


def run_phase1_sync(
    ctx: Phase1Context,
    candidates: tuple[ScannedFileCandidate, ...],
    checkpoint: IndexingCheckpoint,
) -> tuple[int, int, int, IndexingCheckpoint, bool, list[str]]:
    """Sync all Phase 1 candidates A-to-Z with periodic checkpointing and pause checks."""
    parsed, skipped, failed = 0, 0, 0
    diagnostics: list[str] = []
    active = checkpoint
    started = time.monotonic()
    total = len(candidates)
    for idx, cand in enumerate(candidates, start=1):
        if is_pause_signaled(ctx.checkpoints, ctx.pause_requested):
            paused_cp = pause_checkpoint(active, updated_at=ctx.clock(), note="paused by user")
            ctx.checkpoints.save_checkpoint(paused_cp)
            return parsed, skipped, failed, paused_cp, True, diagnostics
        status, note = sync_single_candidate(ctx, cand)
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
                "last_file_path": cand.relative_path,
                "processed_files": idx,
                "updated_at": ctx.clock(),
            }
        )
        if idx % 25 == 0 or idx == total:
            ctx.checkpoints.save_checkpoint(active)
        emit_phase1_progress(ctx.on_progress, active, total, started)
    return parsed, skipped, failed, active, False, diagnostics
