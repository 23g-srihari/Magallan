"""Shared application orchestration for magallan rebuild across CLI and IDEs."""

import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from magallan.adapters.storage import (
    WorkspaceJobLock,
    is_workspace_job_active,
    resolve_workspace_storage_settings,
)
from magallan.adapters.storage.sqlite_health import inspect_db_readonly, unlink_db_artifacts
from magallan.app._sync_helpers import check_sync_ssd_budget
from magallan.app.index_command import (
    IndexCommandOptions,
    format_cli_mode_name,
    measure_db_files_bytes,
    normalize_cli_mode,
    plan_workspace_index,
)
from magallan.app.indexing_service import IndexingDependencies, IndexingService
from magallan.domain.indexing import (
    CheckpointStatus,
    IndexCommandPlan,
    IndexingMode,
    IndexingProgress,
    RebuildCliStatus,
    RebuildCommandOutcome,
)
from magallan.errors import ModelUnavailableError


@dataclass(frozen=True, slots=True)
class RebuildCommandOptions:
    """Bundled inputs for planning and executing a clean index rebuild."""

    workspace_root: Path
    requested_mode: str | None = None
    use_local: bool = False
    data_dir_override: Path | None = None
    deps_factory: Callable[[Path], IndexingDependencies] | None = None
    on_progress: Callable[[IndexingProgress], None] | None = None
    pause_requested: Callable[[], bool] | None = None
    home_dir: Path | None = None


def plan_workspace_rebuild(options: RebuildCommandOptions) -> IndexCommandPlan:
    """Scan workspace read-only before confirming or wiping an existing index DB."""
    return plan_workspace_index(
        IndexCommandOptions(
            workspace_root=options.workspace_root,
            requested_mode=options.requested_mode,
            use_local=options.use_local,
            data_dir_override=options.data_dir_override,
            deps_factory=options.deps_factory,
            home_dir=options.home_dir,
        )
    )


def _stub_rebuild_outcome(
    status: RebuildCliStatus,
    mode_label: str,
    plan: IndexCommandPlan,
    message: str,
    *,
    replaced_existing: bool = False,
) -> RebuildCommandOutcome:
    return RebuildCommandOutcome(
        status=status,
        mode=mode_label,
        workspace_root=plan.workspace_root,
        storage_mode=plan.storage_mode,
        db_path=plan.db_path,
        replaced_existing=replaced_existing,
        message=message,
    )


def _preflight_rebuild_guards(
    plan: IndexCommandPlan,
    target_mode: IndexingMode,
    deps: IndexingDependencies,
) -> RebuildCommandOutcome | None:
    mode_label = format_cli_mode_name(target_mode)
    if plan.estimate.total_files == 0:
        return _stub_rebuild_outcome(
            RebuildCliStatus.EMPTY_REPO, mode_label, plan, "No supported source files found."
        )
    db_path = Path(plan.db_path)
    active, pid = is_workspace_job_active(db_path)
    if active:
        pid_note = f" (PID {pid})" if pid is not None else ""
        return _stub_rebuild_outcome(
            RebuildCliStatus.ALREADY_RUNNING,
            mode_label,
            plan,
            f"Indexing is already running in this workspace{pid_note}. "
            "Wait for it to finish or run 'magallan pause' first.",
        )
    resolved = Path(plan.workspace_root)
    free_target = db_path.parent if db_path.parent.exists() else resolved
    free_bytes = (
        deps.free_bytes_fn()
        if deps.free_bytes_fn is not None
        else shutil.disk_usage(free_target).free
    )
    meta = (plan.workspace_root, plan.storage_mode, plan.db_path)
    ssd_err = check_sync_ssd_budget(
        target_mode, (plan.estimate.total_files, plan.estimate.total_source_bytes), free_bytes, meta
    )
    if ssd_err is not None:
        return _stub_rebuild_outcome(RebuildCliStatus.FAILED, mode_label, plan, ssd_err.message)
    return None


def _format_rebuild_result(
    plan: IndexCommandPlan,
    run_summary: Any,
    after: Any,
    timing: tuple[float, int],
    meta_flags: tuple[str, bool],
) -> RebuildCommandOutcome:
    elapsed, db_bytes = timing
    mode_label, had_existing = meta_flags
    if run_summary.paused:
        status = RebuildCliStatus.PAUSED
        msg = "Rebuild paused safely. Run 'magallan resume' later to continue."
    elif run_summary.checkpoint.status == CheckpointStatus.FAILED:
        status = RebuildCliStatus.FAILED
        msg = run_summary.diagnostics[0] if run_summary.diagnostics else "Rebuild failed."
    else:
        status = RebuildCliStatus.REBUILT
        msg = f"Rebuilt {after.total_files} files cleanly in {mode_label.title()} mode."
    return RebuildCommandOutcome(
        status=status,
        mode=mode_label,
        workspace_root=plan.workspace_root,
        storage_mode=plan.storage_mode,
        db_path=plan.db_path,
        replaced_existing=had_existing,
        total_files=after.total_files,
        parsed_files=run_summary.parsed_files,
        embedded_symbols=after.embedded_symbols,
        provider_used=run_summary.provider_used,
        elapsed_seconds=elapsed,
        db_size_bytes=db_bytes,
        message=msg,
        diagnostics=run_summary.diagnostics,
    )


def execute_workspace_rebuild(
    plan: IndexCommandPlan,
    options: RebuildCommandOptions,
) -> RebuildCommandOutcome:
    """Verify safety guards first, wipe DB artifacts (keeping .bak), and rebuild cleanly."""
    target_mode = normalize_cli_mode(options.requested_mode)
    mode_label = format_cli_mode_name(target_mode)
    resolved = Path(plan.workspace_root)
    deps = options.deps_factory(resolved) if options.deps_factory else IndexingDependencies()
    blocked = _preflight_rebuild_guards(plan, target_mode, deps)
    if blocked is not None:
        return blocked

    cfg, _, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=True,
    )
    started = time.monotonic()
    with WorkspaceJobLock(db_path) as acquired:
        if not acquired:
            return _stub_rebuild_outcome(
                RebuildCliStatus.ALREADY_RUNNING,
                mode_label,
                plan,
                "Indexing is already running in this workspace. Wait or run 'magallan pause'.",
            )
        had_existing = db_path.exists()
        try:
            unlink_db_artifacts(db_path)
        except OSError as exc:
            return _stub_rebuild_outcome(
                RebuildCliStatus.FAILED,
                mode_label,
                plan,
                f"Cannot remove existing DB ({exc}). Close any open IDE/server using it.",
            )
        try:
            with IndexingService(resolved, settings=cfg, deps=deps) as svc:
                run_summary = svc.index(
                    target_mode,
                    pause_requested=options.pause_requested,
                    on_progress=options.on_progress,
                )
        except ModelUnavailableError as exc:
            health = inspect_db_readonly(db_path, cfg)
            return RebuildCommandOutcome(
                status=RebuildCliStatus.FAILED,
                mode=mode_label,
                workspace_root=plan.workspace_root,
                storage_mode=plan.storage_mode,
                db_path=plan.db_path,
                replaced_existing=had_existing,
                total_files=health.total_files,
                embedded_symbols=health.embedded_symbols,
                elapsed_seconds=round(max(0.0, time.monotonic() - started), 2),
                db_size_bytes=measure_db_files_bytes(db_path),
                message=(
                    f"Smart mode AI model unavailable ({exc}). Rebuilt Fast index "
                    f"({health.total_files} files); run 'magallan doctor' to inspect."
                ),
                diagnostics=(str(exc),),
            )
    elapsed = round(max(0.0, time.monotonic() - started), 2)
    after = inspect_db_readonly(db_path, cfg)
    return _format_rebuild_result(
        plan,
        run_summary,
        after,
        (elapsed, measure_db_files_bytes(db_path)),
        (mode_label, had_existing),
    )


__all__ = ["RebuildCommandOptions", "execute_workspace_rebuild", "plan_workspace_rebuild"]
