"""AppData connected-codebase registry tracking per-repo init and uninit cleanly."""

import os
from collections.abc import Mapping
from pathlib import Path

from magallan.adapters.filesystem._editor_targets import atomic_write_text
from magallan.domain.indexing import (
    CONNECTED_WORKSPACES_FILENAME,
    ConnectedWorkspacesRegistry,
    canonical_workspace_key,
    resolve_os_indexes_root,
)


def resolve_connected_registry_path(
    *,
    data_dir_override: Path | None = None,
    home_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Resolve AppData/Magallan/connected.json keeping all git repos free of tracking files."""
    if data_dir_override is not None:
        base_dir = data_dir_override.expanduser().resolve(strict=False)
    else:
        env_map = env if env is not None else os.environ
        base_dir = resolve_os_indexes_root(env=env_map, home_dir=home_dir).parent
    return base_dir / CONNECTED_WORKSPACES_FILENAME


def load_connected_workspaces(
    *,
    data_dir_override: Path | None = None,
    home_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """Load registered codebase paths from AppData cleanly without raising on corrupt files."""
    reg_path = resolve_connected_registry_path(
        data_dir_override=data_dir_override, home_dir=home_dir, env=env
    )
    if reg_path.is_symlink() or not reg_path.is_file():
        return ()
    try:
        parsed = ConnectedWorkspacesRegistry.model_validate_json(
            reg_path.read_text(encoding="utf-8")
        )
        return parsed.workspaces
    except (OSError, ValueError):
        return ()


def _save_connected_workspaces(
    reg_path: Path,
    workspaces: tuple[str, ...],
) -> None:
    if not workspaces:
        if reg_path.is_file() and not reg_path.is_symlink():
            reg_path.unlink()
        return
    registry = ConnectedWorkspacesRegistry(workspaces=workspaces)
    atomic_write_text(reg_path, registry.model_dump_json(indent=2) + "\n")


def register_connected_workspace(
    workspace_root: Path,
    *,
    data_dir_override: Path | None = None,
    home_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """Add workspace_root to AppData connected registry idempotently."""
    reg_path = resolve_connected_registry_path(
        data_dir_override=data_dir_override, home_dir=home_dir, env=env
    )
    existing = load_connected_workspaces(
        data_dir_override=data_dir_override, home_dir=home_dir, env=env
    )
    target_key = canonical_workspace_key(workspace_root)
    if any(canonical_workspace_key(Path(saved)) == target_key for saved in existing):
        return existing
    updated = (*existing, workspace_root.resolve(strict=False).as_posix())
    _save_connected_workspaces(reg_path, updated)
    return updated


def unregister_connected_workspaces(
    workspace_root: Path,
    *,
    remove_all: bool = False,
    dry_run: bool = False,
    data_dir_override: Path | None = None,
    home_dir: Path | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Remove one repo or all repos from connected.json, returning (removed, remaining)."""
    reg_path = resolve_connected_registry_path(
        data_dir_override=data_dir_override, home_dir=home_dir
    )
    existing = load_connected_workspaces(data_dir_override=data_dir_override, home_dir=home_dir)
    if remove_all:
        if not dry_run:
            _save_connected_workspaces(reg_path, ())
        return existing, ()
    target_key = canonical_workspace_key(workspace_root)
    removed = tuple(
        saved for saved in existing if canonical_workspace_key(Path(saved)) == target_key
    )
    remaining = tuple(
        saved for saved in existing if canonical_workspace_key(Path(saved)) != target_key
    )
    if removed and not dry_run:
        _save_connected_workspaces(reg_path, remaining)
    return removed, remaining


__all__ = [
    "load_connected_workspaces",
    "register_connected_workspace",
    "resolve_connected_registry_path",
    "unregister_connected_workspaces",
]
