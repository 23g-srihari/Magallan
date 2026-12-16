"""OS AppData directory provisioning and workspace sidecar metadata I/O."""

import os
import shutil
from collections.abc import Sequence
from pathlib import Path

from magallan.adapters.embeddings.gpu_probe import detect_gpu_provider_candidates
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.clock import utc_now
from magallan.config import MagallanSettings, load_settings
from magallan.domain.indexing import (
    INDEX_DB_FILENAME,
    PHASE1_PARALLEL_FILE_THRESHOLD,
    WORKSPACE_META_FILENAME,
    PruneWorkspacesResult,
    WorkspaceConfigSnapshot,
    WorkspaceEntryStatus,
    WorkspaceIndexEntry,
    WorkspaceIndexRecord,
    build_workspace_folder_name,
    build_workspace_record,
    compute_cpu_onnx_threads,
    compute_phase1_worker_count,
    compute_saturated_onnx_threads,
    is_prunable_workspace_entry,
    resolve_os_indexes_root,
)
from magallan.errors import ConfigurationError, StorageError


def resolve_global_indexes_root(data_dir_override: Path | None = None) -> Path:
    """Return the cross-OS base directory containing isolated per-repo indexes."""
    if data_dir_override is not None:
        return data_dir_override.expanduser().resolve(strict=False) / "indexes"
    return resolve_os_indexes_root(env=os.environ)


def read_workspace_record(index_dir: Path) -> WorkspaceIndexRecord | None:
    """Read and validate workspace.json from an index folder, or return None if absent."""
    meta_path = index_dir / WORKSPACE_META_FILENAME
    if not meta_path.is_file():
        return None
    try:
        return WorkspaceIndexRecord.model_validate_json(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_workspace_record(index_dir: Path, record: WorkspaceIndexRecord) -> None:
    meta_path = index_dir / WORKSPACE_META_FILENAME
    existing = read_workspace_record(index_dir)
    if (
        existing is not None
        and existing.workspace_root == record.workspace_root
        and existing.folder_key == record.folder_key
    ):
        return
    try:
        index_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = index_dir / f"{WORKSPACE_META_FILENAME}.tmp"
        tmp_path.write_text(record.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp_path, meta_path)
    except OSError as exc:
        raise StorageError(
            f"Failed writing workspace metadata at {meta_path}: {exc}",
            code="workspace_meta_write_failed",
            context={"meta_path": str(meta_path)},
        ) from exc


def resolve_workspace_storage_settings(
    workspace_root: Path,
    *,
    base_settings: MagallanSettings | None = None,
    use_local: bool = False,
    data_dir_override: Path | None = None,
    write_meta: bool = True,
) -> tuple[MagallanSettings, WorkspaceIndexRecord, Path]:
    """Return settings configured for global AppData (default) or local repo DB."""
    effective = base_settings or load_settings()
    resolved_root = workspace_root.expanduser().resolve()
    if use_local:
        local_db = (resolved_root / effective.db_relative_path).resolve(strict=False)
        local_dir = local_db.parent
        local_record = build_workspace_record(
            resolved_root,
            local_dir.name,
            is_local=True,
            created_at=utc_now(),
        )
        local_settings = (
            effective.model_copy(update={"index_storage_dir": None})
            if effective.index_storage_dir is not None
            else effective
        )
        return local_settings, local_record, local_db

    indexes_root = resolve_global_indexes_root(data_dir_override=data_dir_override)
    folder_key = build_workspace_folder_name(resolved_root)
    target_dir = indexes_root / folder_key
    record = build_workspace_record(
        resolved_root,
        folder_key,
        is_local=False,
        created_at=utc_now(),
    )
    if write_meta:
        _write_workspace_record(target_dir, record)
    db_path = target_dir / INDEX_DB_FILENAME
    return effective.model_copy(update={"index_storage_dir": str(target_dir)}), record, db_path


def _measure_dir_bytes(target_dir: Path) -> int:
    total = 0
    try:
        with os.scandir(target_dir) as entries:
            for item_entry in entries:
                if item_entry.is_file(follow_symlinks=False):
                    total += item_entry.stat(follow_symlinks=False).st_size
    except OSError:
        return total
    return total


def _classify_workspace_status(
    *,
    db_exists: bool,
    is_healthy: bool,
    total_files: int,
    has_record: bool,
    repo_exists: bool,
) -> WorkspaceEntryStatus:
    if db_exists and not is_healthy:
        return WorkspaceEntryStatus.CORRUPT_DB
    if not has_record:
        return WorkspaceEntryStatus.ORPHAN
    if not repo_exists:
        return WorkspaceEntryStatus.MISSING_REPO
    if not db_exists or total_files == 0:
        return WorkspaceEntryStatus.EMPTY
    return WorkspaceEntryStatus.OK


def _inspect_workspace_entry(entry_dir: Path, settings: MagallanSettings) -> WorkspaceIndexEntry:
    db_path = entry_dir / INDEX_DB_FILENAME
    record = read_workspace_record(entry_dir)
    repo_root = record.workspace_root if record is not None else "<unknown>"
    repo_exists = record is not None and Path(record.workspace_root).is_dir()
    health = inspect_db_readonly(db_path, settings)
    status = _classify_workspace_status(
        db_exists=health.db_exists,
        is_healthy=health.is_healthy,
        total_files=health.total_files,
        has_record=record is not None,
        repo_exists=repo_exists,
    )
    return WorkspaceIndexEntry(
        folder_key=entry_dir.name,
        workspace_root=repo_root,
        status=status,
        total_files=health.total_files,
        total_symbols=health.total_symbols,
        embedded_symbols=health.embedded_symbols,
        size_bytes=_measure_dir_bytes(entry_dir),
        db_path=db_path.as_posix(),
    )


def list_stored_workspaces(
    *,
    base_settings: MagallanSettings | None = None,
    data_dir_override: Path | None = None,
) -> tuple[WorkspaceIndexEntry, ...]:
    """Scan global index directories and return sorted metadata, counts, and disk usage."""
    indexes_root = resolve_global_indexes_root(data_dir_override=data_dir_override)
    if not indexes_root.is_dir():
        return ()
    effective = base_settings or load_settings()
    entries: list[WorkspaceIndexEntry] = []
    try:
        candidates = sorted(
            (
                Path(item_entry.path)
                for item_entry in os.scandir(indexes_root)
                if item_entry.is_dir(follow_symlinks=False)
            ),
            key=lambda candidate: candidate.name.lower(),
        )
    except OSError:
        return ()
    for entry_dir in candidates:
        entries.append(_inspect_workspace_entry(entry_dir, effective))
    entries.sort(key=lambda entry: (entry.workspace_root.lower(), entry.folder_key.lower()))
    return tuple(entries)


def find_prunable_workspaces(
    *,
    base_settings: MagallanSettings | None = None,
    data_dir_override: Path | None = None,
) -> tuple[WorkspaceIndexEntry, ...]:
    """Return stored workspace indexes whose repository directory no longer exists."""
    entries = list_stored_workspaces(
        base_settings=base_settings, data_dir_override=data_dir_override
    )
    prunable: list[WorkspaceIndexEntry] = []
    for entry in entries:
        repo_exists = entry.workspace_root != "<unknown>" and Path(entry.workspace_root).is_dir()
        if is_prunable_workspace_entry(entry, repo_dir_exists=repo_exists):
            prunable.append(entry)
    return tuple(prunable)


def prune_stored_workspaces(
    *,
    dry_run: bool = False,
    base_settings: MagallanSettings | None = None,
    data_dir_override: Path | None = None,
) -> PruneWorkspacesResult:
    """Delete leftover AppData index directories whose source repos are gone."""
    candidates = find_prunable_workspaces(
        base_settings=base_settings, data_dir_override=data_dir_override
    )
    if dry_run or not candidates:
        return PruneWorkspacesResult(
            candidates=candidates,
            freed_bytes=sum(entry.size_bytes for entry in candidates),
            dry_run=dry_run,
        )
    indexes_root = resolve_global_indexes_root(data_dir_override=data_dir_override)
    removed: list[WorkspaceIndexEntry] = []
    failed: list[tuple[str, str]] = []
    for entry in candidates:
        target_dir = (indexes_root / entry.folder_key).resolve(strict=False)
        if target_dir.parent != indexes_root or target_dir.is_symlink() or not target_dir.is_dir():
            failed.append((entry.folder_key, f"Unsafe or missing target path: {target_dir}"))
            continue
        try:
            shutil.rmtree(target_dir)
            removed.append(entry)
        except OSError as exc:
            failed.append((entry.folder_key, str(exc)))
    return PruneWorkspacesResult(
        candidates=candidates,
        removed=tuple(removed),
        failed=tuple(failed),
        freed_bytes=sum(entry.size_bytes for entry in removed),
        dry_run=False,
    )


def read_workspace_config_snapshot(
    workspace_root: Path,
    *,
    use_local: bool = False,
    data_dir_override: Path | None = None,
    cpu_count_override: int | None = None,
    gpu_providers_override: Sequence[str] | None = None,
) -> WorkspaceConfigSnapshot:
    """Return read-only workspace storage paths and auto CPU/GPU thread settings."""
    resolved_root = workspace_root.expanduser().resolve(strict=False)
    if not resolved_root.is_dir():
        raise ConfigurationError(
            f"Workspace directory does not exist: {resolved_root}",
            code="invalid_workspace_path",
            context={"workspace_root": str(resolved_root)},
        )
    _, record, db_path = resolve_workspace_storage_settings(
        resolved_root,
        use_local=use_local,
        data_dir_override=data_dir_override,
        write_meta=False,
    )
    indexes_root = resolve_global_indexes_root(data_dir_override=data_dir_override)
    raw_cores = os.cpu_count() if cpu_count_override is None else cpu_count_override
    detected_cores = raw_cores if (raw_cores is not None and raw_cores > 0) else None
    gpu_list = (
        detect_gpu_provider_candidates()
        if gpu_providers_override is None
        else tuple(gpu_providers_override)
    )
    return WorkspaceConfigSnapshot(
        workspace_root=record.workspace_root,
        folder_key=record.folder_key,
        storage_mode=record.storage_mode,
        indexes_root=indexes_root.as_posix(),
        db_path=db_path.as_posix(),
        db_exists=db_path.is_file(),
        has_magallanignore=(resolved_root / ".magallanignore").is_file(),
        data_dir_overridden=bool(
            data_dir_override is not None or os.environ.get("MAGALLAN_DATA_DIR", "").strip()
        ),
        detected_cpu_cores=detected_cores,
        fast_workers=compute_phase1_worker_count(
            detected_cores, PHASE1_PARALLEL_FILE_THRESHOLD + 1
        ),
        smart_cpu_threads=compute_cpu_onnx_threads(detected_cores),
        smart_burst_threads=compute_saturated_onnx_threads(detected_cores),
        gpu_providers=gpu_list,
    )
