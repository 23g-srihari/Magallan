"""Shared application orchestration for magallan index across CLI and IDE extensions."""

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.embeddings.gpu_probe import detect_gpu_provider_candidates
from magallan.adapters.filesystem import SafeWorkspaceScanner
from magallan.adapters.filesystem._editor_targets import validate_uninit_workspace
from magallan.adapters.storage import SqliteCheckpointStore, resolve_workspace_storage_settings
from magallan.adapters.storage.sqlite_health import WAL_SUFFIXES, inspect_db_readonly
from magallan.app.indexing_service import IndexingDependencies, IndexingService
from magallan.config import MagallanSettings
from magallan.domain.contracts import IndexHealth
from magallan.domain.indexing import (
    CheckpointStatus,
    IndexCliStatus,
    IndexCommandOutcome,
    IndexCommandPlan,
    IndexingCheckpoint,
    IndexingMode,
    IndexingProgress,
    estimate_indexing_plan,
)
from magallan.errors import ConfigurationError, ModelUnavailableError, StorageError

_MODE_ALIASES: dict[str, IndexingMode] = {
    "fast": IndexingMode.INSTANT,
    "instant": IndexingMode.INSTANT,
    "1": IndexingMode.INSTANT,
    "smart": IndexingMode.SHORT_CARD_AI,
    "short_card_ai": IndexingMode.SHORT_CARD_AI,
    "2": IndexingMode.SHORT_CARD_AI,
}


@dataclass(frozen=True, slots=True)
class IndexCommandOptions:
    """Bundled inputs for planning and executing magallan index."""

    workspace_root: Path
    requested_mode: str | None = None
    use_local: bool = False
    data_dir_override: Path | None = None
    deps_factory: Callable[[Path], IndexingDependencies] | None = None
    on_progress: Callable[[IndexingProgress], None] | None = None
    pause_requested: Callable[[], bool] | None = None
    home_dir: Path | None = None


def normalize_cli_mode(raw_mode: str | None) -> IndexingMode:
    """Parse user-facing fast/smart (or 1/2) selection into IndexingMode."""
    if raw_mode is None:
        return IndexingMode.INSTANT
    key = raw_mode.strip().lower()
    mode = _MODE_ALIASES.get(key)
    if mode is None:
        raise ConfigurationError(
            f"Unknown mode {raw_mode!r}. Use 'fast' or 'smart'.",
            code="invalid_index_mode",
        )
    return mode


def format_cli_mode_name(mode: IndexingMode) -> str:
    """Map internal IndexingMode enum values back to user-facing fast/smart labels."""
    if mode == IndexingMode.INSTANT:
        return "fast"
    if mode == IndexingMode.SHORT_CARD_AI:
        return "smart"
    return mode.value


def _measure_db_files_bytes(db_path: Path) -> int:
    total = 0
    for suffix in ("", *WAL_SUFFIXES):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.is_file():
            total += candidate.stat().st_size
    return total


def _resolve_existing_mode(health: IndexHealth) -> str:
    if health.db_exists and not health.is_healthy:
        return "corrupt"
    if health.embedded_symbols > 0:
        return "smart"
    if health.total_files > 0:
        return "fast"
    return "none"


def _load_safe_checkpoint(
    workspace_root: Path,
    settings_ro: MagallanSettings,
    health: IndexHealth,
) -> IndexingCheckpoint | None:
    if not health.db_exists or not health.is_healthy:
        return None
    try:
        return SqliteCheckpointStore(workspace_root, settings=settings_ro).load_checkpoint()
    except StorageError:
        return None


def plan_workspace_index(options: IndexCommandOptions) -> IndexCommandPlan:
    """Scan workspace read-only and compute hardware estimates plus existing index state."""
    resolved = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    settings_ro, record, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    health = inspect_db_readonly(db_path, settings_ro)
    checkpoint = _load_safe_checkpoint(resolved, settings_ro, health)
    has_paused = checkpoint is not None and checkpoint.status in {
        CheckpointStatus.PAUSED,
        CheckpointStatus.RUNNING,
    }
    custom_deps = options.deps_factory(resolved) if options.deps_factory is not None else None
    scanner = (
        custom_deps.scanner
        if custom_deps is not None and custom_deps.scanner is not None
        else SafeWorkspaceScanner(resolved, settings=settings_ro)
    )
    scan_result = scanner.scan()
    gpu_list = detect_gpu_provider_candidates()
    estimate = estimate_indexing_plan(
        len(scan_result.candidates),
        cpu_cores=os.cpu_count(),
        has_gpu=bool(gpu_list),
    )
    return IndexCommandPlan(
        workspace_root=record.workspace_root,
        storage_mode=record.storage_mode,
        db_path=db_path.as_posix(),
        existing_mode=_resolve_existing_mode(health),
        existing_files=health.total_files,
        existing_symbols=health.total_symbols,
        embedded_symbols=health.embedded_symbols,
        is_corrupt_db=health.db_exists and not health.is_healthy,
        has_paused_checkpoint=has_paused,
        checkpoint_phase=checkpoint.phase if has_paused and checkpoint is not None else 0,
        checkpoint_mode=format_cli_mode_name(checkpoint.mode)
        if has_paused and checkpoint is not None
        else "",
        estimate=estimate,
        gpu_providers=gpu_list,
    )


def _plan_outcome(
    plan: IndexCommandPlan,
    status: IndexCliStatus,
    mode: str,
    message: str,
) -> IndexCommandOutcome:
    return IndexCommandOutcome(
        status=status,
        mode=mode,
        workspace_root=plan.workspace_root,
        storage_mode=plan.storage_mode,
        db_path=plan.db_path,
        message=message,
        total_files=plan.existing_files,
        total_symbols=plan.existing_symbols,
        embedded_symbols=plan.embedded_symbols,
    )


def _check_preconditions(
    plan: IndexCommandPlan,
    target_mode: IndexingMode,
) -> IndexCommandOutcome | None:
    mode_label = format_cli_mode_name(target_mode)
    if plan.estimate.total_files == 0:
        return _plan_outcome(
            plan, IndexCliStatus.EMPTY_REPO, mode_label, "No supported source files found to index."
        )
    if plan.is_corrupt_db:
        return _plan_outcome(
            plan,
            IndexCliStatus.CORRUPT_DB,
            mode_label,
            "Existing index DB is damaged. Run 'magallan restore' or 'magallan rebuild'.",
        )
    if plan.has_paused_checkpoint:
        return _plan_outcome(
            plan,
            IndexCliStatus.PAUSED_EXISTS,
            plan.checkpoint_mode or mode_label,
            f"Previous {plan.checkpoint_mode} index job stopped at phase "
            f"{plan.checkpoint_phase}. Run 'magallan resume' to continue, "
            "or 'magallan rebuild' to start fresh.",
        )
    if plan.existing_mode == "smart":
        return _plan_outcome(
            plan,
            IndexCliStatus.ALREADY_INDEXED,
            "smart",
            f"Already indexed in Smart mode ({plan.existing_files} files, "
            f"{plan.embedded_symbols} AI vectors). Run 'magallan sync' for recent edits.",
        )
    if plan.existing_mode == "fast" and target_mode == IndexingMode.INSTANT:
        return _plan_outcome(
            plan,
            IndexCliStatus.ALREADY_INDEXED,
            "fast",
            f"Already indexed in Fast mode ({plan.existing_files} files). "
            "Run 'magallan sync' for recent edits, or 'magallan index --mode smart' to upgrade.",
        )
    return None


def execute_workspace_index(
    plan: IndexCommandPlan,
    options: IndexCommandOptions,
) -> IndexCommandOutcome:
    """Run Fast or Smart indexing cleanly, guarding existing indexes, disk space, and Ctrl+C."""
    target_mode = normalize_cli_mode(options.requested_mode)
    mode_label = format_cli_mode_name(target_mode)
    blocked = _check_preconditions(plan, target_mode)
    if blocked is not None:
        return blocked

    resolved = Path(plan.workspace_root)
    cfg, _, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=True,
    )
    deps = (
        options.deps_factory(resolved)
        if options.deps_factory is not None
        else IndexingDependencies()
    )
    started = time.monotonic()
    try:
        with IndexingService(resolved, settings=cfg, deps=deps) as svc:
            result = svc.index(
                target_mode,
                pause_requested=options.pause_requested,
                on_progress=options.on_progress,
            )
    except ModelUnavailableError as exc:
        health = inspect_db_readonly(db_path, cfg)
        return IndexCommandOutcome(
            status=IndexCliStatus.FAILED,
            mode=mode_label,
            workspace_root=plan.workspace_root,
            storage_mode=plan.storage_mode,
            db_path=plan.db_path,
            message=(
                f"Smart mode AI model unavailable ({exc}). Fast index ({health.total_files} "
                "files) is intact; run 'magallan doctor' to inspect model cache."
            ),
            total_files=health.total_files,
            total_symbols=health.total_symbols,
            embedded_symbols=health.embedded_symbols,
            elapsed_seconds=round(max(0.0, time.monotonic() - started), 2),
            db_size_bytes=_measure_db_files_bytes(db_path),
            diagnostics=(str(exc),),
        )

    elapsed = round(max(0.0, time.monotonic() - started), 2)
    health = inspect_db_readonly(db_path, cfg)
    db_bytes = _measure_db_files_bytes(db_path)
    if result.paused:
        return IndexCommandOutcome(
            status=IndexCliStatus.PAUSED,
            mode=mode_label,
            workspace_root=plan.workspace_root,
            storage_mode=plan.storage_mode,
            db_path=plan.db_path,
            message="Indexing paused safely. Run 'magallan resume' later to continue.",
            total_files=health.total_files,
            parsed_files=result.parsed_files,
            skipped_unchanged_files=result.skipped_unchanged_files,
            total_symbols=health.total_symbols,
            embedded_symbols=health.embedded_symbols,
            provider_used=result.provider_used,
            elapsed_seconds=elapsed,
            db_size_bytes=db_bytes,
            diagnostics=result.diagnostics,
        )
    if result.checkpoint.status == CheckpointStatus.FAILED:
        return IndexCommandOutcome(
            status=IndexCliStatus.FAILED,
            mode=mode_label,
            workspace_root=plan.workspace_root,
            storage_mode=plan.storage_mode,
            db_path=plan.db_path,
            message=result.diagnostics[0] if result.diagnostics else "Indexing failed.",
            total_files=health.total_files,
            parsed_files=result.parsed_files,
            skipped_unchanged_files=result.skipped_unchanged_files,
            total_symbols=health.total_symbols,
            embedded_symbols=health.embedded_symbols,
            provider_used=result.provider_used,
            elapsed_seconds=elapsed,
            db_size_bytes=db_bytes,
            diagnostics=result.diagnostics,
        )
    was_upgrade = plan.existing_mode == "fast" and target_mode == IndexingMode.SHORT_CARD_AI
    return IndexCommandOutcome(
        status=IndexCliStatus.UPGRADED if was_upgrade else IndexCliStatus.INDEXED,
        mode=mode_label,
        workspace_root=plan.workspace_root,
        storage_mode=plan.storage_mode,
        db_path=plan.db_path,
        message=(
            f"Upgraded to Smart mode ({health.total_files} files, "
            f"{health.embedded_symbols} AI vectors)."
            if was_upgrade
            else f"Indexed {health.total_files} files in {mode_label.title()} mode."
        ),
        total_files=health.total_files,
        parsed_files=result.parsed_files,
        skipped_unchanged_files=result.skipped_unchanged_files,
        total_symbols=health.total_symbols,
        embedded_symbols=health.embedded_symbols,
        provider_used=result.provider_used,
        elapsed_seconds=elapsed,
        db_size_bytes=db_bytes,
        diagnostics=result.diagnostics,
    )


__all__ = [
    "IndexCommandOptions",
    "execute_workspace_index",
    "format_cli_mode_name",
    "normalize_cli_mode",
    "plan_workspace_index",
]
