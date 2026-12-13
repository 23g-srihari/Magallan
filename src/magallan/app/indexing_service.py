"""Application service orchestrating progressive Phase 1 Instant and Phase 2 Short-Card AI."""

import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import TracebackType

from magallan.adapters.filesystem import SafeWorkspaceScanner
from magallan.adapters.parsing.tree_sitter_parser import TreeSitterCodeParser
from magallan.adapters.storage import (
    SqliteCheckpointStore,
    SqliteEmbeddingQueue,
    SqliteIndexStore,
    SqliteVectorIndex,
)
from magallan.app._indexing_phase2 import (
    EmbedderFactory,
    Phase2Context,
    emit_phase1_progress,
    file_bytes_hash,
    is_pause_signaled,
    run_phase2_embeddings,
)
from magallan.clock import utc_now
from magallan.config import MagallanSettings, load_settings
from magallan.domain.indexing import (
    PHASE1_SSD_BUFFER_BYTES,
    CheckpointStatus,
    IndexingCheckpoint,
    IndexingMode,
    IndexingProgress,
    IndexingRunResult,
    ScannedFileCandidate,
    WorkspaceScanResult,
    check_ssd_free_space,
    complete_checkpoint,
    estimate_indexing_plan,
    fail_checkpoint,
    pause_checkpoint,
    start_checkpoint,
)
from magallan.errors import ConfigurationError, MagallanError
from magallan.ports import (
    CheckpointStore,
    CodeParser,
    IndexStore,
    SymbolEmbeddingQueue,
    VectorIndex,
    WorkspaceScanner,
)


@dataclass(frozen=True, slots=True)
class IndexingDependencies:
    """Optional port overrides for dependency injection and deterministic testing."""

    scanner: WorkspaceScanner | None = None
    parser: CodeParser | None = None
    store: IndexStore | None = None
    embedding_queue: SymbolEmbeddingQueue | None = None
    checkpoint_store: CheckpointStore | None = None
    vector_index: VectorIndex | None = None
    embedder_factory: EmbedderFactory | None = None
    free_bytes_fn: Callable[[], int] | None = None


def _default_free_bytes(workspace_root: Path) -> int:
    return shutil.disk_usage(workspace_root).free


class IndexingService:
    """Orchestrate zero-setup workspace scanning, Phase 1 AST sync, and Phase 2 AI vectors."""

    def __init__(
        self,
        workspace_root: Path | str,
        *,
        settings: MagallanSettings | None = None,
        deps: IndexingDependencies | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._root = Path(workspace_root).resolve()
        self._settings = settings or load_settings()
        self._clock = clock
        custom = deps or IndexingDependencies()
        self._scanner = custom.scanner or SafeWorkspaceScanner(self._root, settings=self._settings)
        self._parser = custom.parser or TreeSitterCodeParser(settings=self._settings)
        self._store = custom.store or SqliteIndexStore(
            self._root, settings=self._settings, clock=clock
        )
        self._queue = custom.embedding_queue or SqliteEmbeddingQueue(
            self._root, settings=self._settings
        )
        self._checkpoints = custom.checkpoint_store or SqliteCheckpointStore(
            self._root, settings=self._settings
        )
        self._vectors = custom.vector_index or SqliteVectorIndex(
            self._root, settings=self._settings
        )
        self._embedder_factory = custom.embedder_factory
        self._free_bytes_fn = custom.free_bytes_fn or (lambda: _default_free_bytes(self._root))

    def __enter__(self) -> "IndexingService":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close underlying index and vector connections cleanly."""
        self._store.close()
        self._vectors.close()

    def index(
        self,
        mode: IndexingMode = IndexingMode.INSTANT,
        *,
        pause_requested: Callable[[], bool] | None = None,
        on_progress: Callable[[IndexingProgress], None] | None = None,
    ) -> IndexingRunResult:
        """Run Phase 1 Instant Mode across 100% of clean files, then Phase 2 if selected."""
        if mode == IndexingMode.CLOUD:
            raise ConfigurationError(
                "Cloud indexing mode is reserved for future enterprise providers; "
                "use IndexingMode.INSTANT or IndexingMode.SHORT_CARD_AI."
            )
        health = self._store.bootstrap()
        vectors_reset = health.total_symbols > 0 and health.embedded_symbols == 0
        scan_result = self._scanner.scan()
        phase1_est = estimate_indexing_plan(len(scan_result.candidates), cpu_cores=os.cpu_count())
        ssd = check_ssd_free_space(
            self._free_bytes_fn(),
            phase1_est.estimated_phase1_bytes,
            buffer_bytes=PHASE1_SSD_BUFFER_BYTES,
        )
        checkpoint = start_checkpoint(
            mode, total_files=len(scan_result.candidates), updated_at=self._clock()
        )
        if not ssd.allowed:
            failed = fail_checkpoint(checkpoint, updated_at=self._clock(), note=ssd.reason)
            self._checkpoints.save_checkpoint(failed)
            return IndexingRunResult(
                mode=mode,
                checkpoint=failed,
                scan_stats=scan_result.stats,
                diagnostics=(ssd.reason,),
            )
        self._checkpoints.save_checkpoint(checkpoint)
        return self._execute_phases(
            scan_result,
            checkpoint,
            vectors_reset=vectors_reset,
            pause_requested=pause_requested,
            on_progress=on_progress,
        )

    def resume(
        self,
        *,
        mode_override: IndexingMode | None = None,
        pause_requested: Callable[[], bool] | None = None,
        on_progress: Callable[[IndexingProgress], None] | None = None,
    ) -> IndexingRunResult:
        """Resume an interrupted or paused run while picking up any edits/deletes."""
        existing = self._checkpoints.load_checkpoint()
        if existing is None:
            return self.index(
                mode_override or IndexingMode.INSTANT,
                pause_requested=pause_requested,
                on_progress=on_progress,
            )
        target_mode = mode_override or existing.mode
        if not existing.can_resume(target_mode):
            return IndexingRunResult(mode=existing.mode, checkpoint=existing)
        health = self._store.bootstrap()
        vectors_reset = health.total_symbols > 0 and health.embedded_symbols == 0
        scan_result = self._scanner.scan()
        resumed_cp = existing.model_copy(
            update={
                "mode": target_mode,
                "status": CheckpointStatus.RUNNING,
                "total_files": len(scan_result.candidates),
                "updated_at": self._clock(),
            }
        )
        self._checkpoints.save_checkpoint(resumed_cp)
        return self._execute_phases(
            scan_result,
            resumed_cp,
            vectors_reset=vectors_reset,
            pause_requested=pause_requested,
            on_progress=on_progress,
        )

    def _execute_phases(
        self,
        scan_result: WorkspaceScanResult,
        checkpoint: IndexingCheckpoint,
        *,
        vectors_reset: bool,
        pause_requested: Callable[[], bool] | None,
        on_progress: Callable[[IndexingProgress], None] | None,
    ) -> IndexingRunResult:
        mode = checkpoint.mode
        deleted = self._prune_deleted_files(scan_result.candidates)
        parsed, skipped, failed, cp, paused, diags = self._run_phase1(
            scan_result.candidates, checkpoint, pause_requested, on_progress
        )
        if paused:
            return IndexingRunResult(
                mode=mode,
                checkpoint=cp,
                scan_stats=scan_result.stats,
                parsed_files=parsed,
                skipped_unchanged_files=skipped,
                deleted_files=deleted,
                failed_files=failed,
                paused=True,
                diagnostics=tuple(diags),
            )
        if mode == IndexingMode.INSTANT:
            done_cp = complete_checkpoint(cp, updated_at=self._clock())
            self._checkpoints.save_checkpoint(done_cp)
            return IndexingRunResult(
                mode=mode,
                checkpoint=done_cp,
                scan_stats=scan_result.stats,
                parsed_files=parsed,
                skipped_unchanged_files=skipped,
                deleted_files=deleted,
                failed_files=failed,
                diagnostics=tuple(diags),
            )
        ctx = Phase2Context(
            settings=self._settings,
            store=self._store,
            queue=self._queue,
            checkpoints=self._checkpoints,
            vector_index=self._vectors,
            embedder_factory=self._embedder_factory,
            free_bytes_fn=self._free_bytes_fn,
            clock=self._clock,
            pause_requested=pause_requested,
            on_progress=on_progress,
        )
        p2 = run_phase2_embeddings(ctx, cp, vectors_reset=vectors_reset)
        return IndexingRunResult(
            mode=mode,
            checkpoint=p2.checkpoint,
            scan_stats=scan_result.stats,
            parsed_files=parsed,
            skipped_unchanged_files=skipped,
            deleted_files=deleted,
            failed_files=failed,
            embedded_symbols=p2.embedded_count,
            provider_used=p2.provider_used,
            paused=p2.paused,
            diagnostics=(*diags, *p2.diagnostics),
        )

    def _prune_deleted_files(self, candidates: tuple[ScannedFileCandidate, ...]) -> int:
        scanned_paths = {cand.relative_path for cand in candidates}
        deleted = 0
        for stale_path in sorted(self._store.list_indexed_files() - scanned_paths):
            if self._store.delete_file(stale_path):
                deleted += 1
        return deleted

    def _run_phase1(
        self,
        candidates: tuple[ScannedFileCandidate, ...],
        checkpoint: IndexingCheckpoint,
        pause_requested: Callable[[], bool] | None,
        on_progress: Callable[[IndexingProgress], None] | None,
    ) -> tuple[int, int, int, IndexingCheckpoint, bool, list[str]]:
        parsed, skipped, failed = 0, 0, 0
        diagnostics: list[str] = []
        active = checkpoint
        started = time.monotonic()
        total = len(candidates)
        for idx, cand in enumerate(candidates, start=1):
            if is_pause_signaled(self._checkpoints, pause_requested):
                paused_cp = pause_checkpoint(
                    active, updated_at=self._clock(), note="paused by user"
                )
                self._checkpoints.save_checkpoint(paused_cp)
                return parsed, skipped, failed, paused_cp, True, diagnostics
            status, note = self._sync_single_file(cand)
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
                    "updated_at": self._clock(),
                }
            )
            if idx % 25 == 0 or idx == total:
                self._checkpoints.save_checkpoint(active)
            emit_phase1_progress(on_progress, active, total, started)
        return parsed, skipped, failed, active, False, diagnostics

    def _sync_single_file(self, cand: ScannedFileCandidate) -> tuple[str, str]:
        abs_path = self._root / cand.relative_path
        try:
            raw_bytes = abs_path.read_bytes()
        except OSError as exc:
            return "failed", f"{cand.relative_path}: {exc}"
        existing = self._store.get_file_skeleton(cand.relative_path)
        if existing is not None and existing.file_hash == file_bytes_hash(raw_bytes):
            return "skipped", ""
        try:
            parsed_file = self._parser.parse_file(cand.relative_path, raw_bytes, self._clock())
            self._store.upsert_parsed_file(parsed_file)
            return "parsed", ""
        except (MagallanError, OSError) as exc:
            return "failed", f"{cand.relative_path}: {exc}"
