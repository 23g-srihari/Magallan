"""Application service orchestrating progressive Phase 1 Instant and Phase 2 Short-Card AI."""

import os
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import TracebackType

from magallan.adapters.embeddings import GpuProbeResult
from magallan.adapters.filesystem import DebouncedWorkspaceWatcher, SafeWorkspaceScanner
from magallan.adapters.parsing.tree_sitter_parser import TreeSitterCodeParser
from magallan.adapters.storage import (
    SqliteCheckpointStore,
    SqliteEmbeddingQueue,
    SqliteIndexStore,
    SqliteVectorIndex,
    create_db_backup,
    repair_sqlite_non_destructive,
)
from magallan.app._indexing_phase1 import Phase1Context, prune_deleted_files, run_phase1_sync
from magallan.app._indexing_phase2 import EmbedderFactory, Phase2Context, run_phase2_embeddings
from magallan.app._indexing_watch import (
    SyncContext,
    resolve_embed_flag,
    sync_changed_workspace_paths,
)
from magallan.clock import utc_now
from magallan.config import MagallanSettings, load_settings
from magallan.domain.indexing import (
    DEFAULT_PHASE1_BATCH_SIZE,
    PHASE1_SSD_BUFFER_BYTES,
    CheckpointStatus,
    IncrementalSyncResult,
    IndexingCheckpoint,
    IndexingMode,
    IndexingProgress,
    IndexingRunResult,
    RecoveryResult,
    WorkspaceScanResult,
    check_ssd_free_space,
    complete_checkpoint,
    estimate_indexing_plan,
    fail_checkpoint,
    start_checkpoint,
)
from magallan.errors import ConfigurationError
from magallan.ports import (
    CheckpointStore,
    CodeParser,
    IndexStore,
    SymbolEmbeddingQueue,
    VectorIndex,
    WorkspaceScanner,
    WorkspaceWatcher,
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
    watcher: WorkspaceWatcher | None = None
    workers: int | None = None
    phase1_batch_size: int = DEFAULT_PHASE1_BATCH_SIZE
    gpu_probe_fn: Callable[[MagallanSettings], GpuProbeResult] | None = None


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
        self._watcher: WorkspaceWatcher = custom.watcher or DebouncedWorkspaceWatcher(
            self._root, settings=self._settings
        )
        self._workers = custom.workers
        self._phase1_batch_size = custom.phase1_batch_size
        self._gpu_probe_fn = custom.gpu_probe_fn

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

    def sync_paths(
        self,
        rel_paths: Sequence[str],
        *,
        mode: IndexingMode = IndexingMode.INSTANT,
    ) -> IncrementalSyncResult:
        """Sync one coalesced batch of added, edited, or deleted files in <1s."""
        sync_ctx = SyncContext(
            workspace_root=self._root,
            settings=self._settings,
            parser=self._parser,
            store=self._store,
            vectors=self._vectors,
            embedder_factory=self._embedder_factory,
            clock=self._clock,
        )
        return sync_changed_workspace_paths(
            sync_ctx, rel_paths, embed_changes=resolve_embed_flag(mode)
        )

    def watch(
        self,
        *,
        mode: IndexingMode = IndexingMode.INSTANT,
        stop_requested: Callable[[], bool] | None = None,
        on_sync: Callable[[IncrementalSyncResult], None] | None = None,
    ) -> int:
        """Watch live file edits continuously until stop_requested returns True."""

        def _handle_batch(batch_paths: Sequence[str]) -> None:
            sync_result = self.sync_paths(batch_paths, mode=mode)
            if on_sync is not None:
                on_sync(sync_result)

        return self._watcher.watch(_handle_batch, stop_requested=stop_requested)

    def create_backup(self) -> Path:
        """Save a verified online .bak snapshot guarding against low disk space."""
        return create_db_backup(
            self._root, settings=self._settings, free_bytes_fn=self._free_bytes_fn
        )

    def recover_index(self) -> RecoveryResult:
        """Run 3-tier non-destructive repair, .bak restore, or fresh rebuild fallback."""
        return repair_sqlite_non_destructive(self._root, settings=self._settings, clock=self._clock)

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
        deleted = prune_deleted_files(self._store, scan_result.candidates)
        p1_ctx = Phase1Context(
            workspace_root=self._root,
            parser=self._parser,
            store=self._store,
            checkpoints=self._checkpoints,
            clock=self._clock,
            pause_requested=pause_requested,
            on_progress=on_progress,
            workers=self._workers,
            batch_size=self._phase1_batch_size,
        )
        parsed, skipped, failed, cp, paused, diags = run_phase1_sync(
            p1_ctx, scan_result.candidates, checkpoint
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
            gpu_probe_fn=self._gpu_probe_fn,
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
