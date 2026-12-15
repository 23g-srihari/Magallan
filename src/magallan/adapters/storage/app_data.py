"""OS AppData directory provisioning and workspace sidecar metadata I/O."""

import os
from pathlib import Path

from magallan.clock import utc_now
from magallan.config import MagallanSettings, load_settings
from magallan.domain.indexing import (
    INDEX_DB_FILENAME,
    WORKSPACE_META_FILENAME,
    WorkspaceIndexRecord,
    build_workspace_folder_name,
    build_workspace_record,
    resolve_os_indexes_root,
)
from magallan.errors import StorageError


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
