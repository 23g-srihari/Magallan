"""Surgical codebase-scoped and --all disconnect helpers for magallan uninit."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem._connected_store import unregister_connected_workspaces
from magallan.adapters.filesystem._editor_targets import (
    atomic_write_text,
    discover_installed_global_targets,
    discover_project_mcp_targets,
    discover_project_rule_targets,
    validate_uninit_workspace,
)
from magallan.domain.indexing import (
    InitActionOutcome,
    McpTargetFormat,
    McpTargetSpec,
    UninitPlanResult,
    infer_mcp_root_key,
    remove_magallan_mcp_json,
    remove_magallan_mcp_toml,
    remove_magallan_rule_block,
)
from magallan.errors import ConfigurationError


@dataclass(frozen=True, slots=True)
class UninitRunOptions:
    """Bundled options controlling per-codebase vs --all magallan uninit."""

    workspace_root: Path
    include_all: bool = False
    dry_run: bool = False
    custom_config_path: Path | None = None
    home_dir: Path | None = None
    env_override: Mapping[str, str] | None = None
    data_dir_override: Path | None = None


def _resolve_uninit_mcp_targets(
    options: UninitRunOptions,
    verified_root: Path,
    *,
    include_globals: bool,
) -> tuple[McpTargetSpec, ...]:
    if options.custom_config_path is not None:
        custom_path = options.custom_config_path.expanduser().resolve(strict=False)
        return (
            McpTargetSpec(
                target_id="custom",
                label=f"Custom Config ({custom_path.name})",
                scope="custom",
                config_path=custom_path.as_posix(),
                root_key=infer_mcp_root_key(custom_path),
                editor_name=f"Custom ({custom_path.name})",
            ),
        )
    targets = list(discover_project_mcp_targets(verified_root, allow_create_default=False))
    if include_globals:
        targets.extend(
            discover_installed_global_targets(home_dir=options.home_dir, env=options.env_override)
        )
    return tuple(targets)


def _apply_uninit_mcp_target(spec: McpTargetSpec, *, dry_run: bool) -> InitActionOutcome | None:
    target_path = Path(spec.config_path)
    if target_path.is_symlink() or target_path.is_dir():
        return InitActionOutcome(
            label=spec.label,
            path=spec.config_path,
            kind="mcp",
            status="failed",
            detail="Refusing symlink or directory target path.",
            editor_name=spec.editor_name,
        )
    if not target_path.is_file():
        return None
    delete_empty = spec.scope == "project" and spec.target_id == "project-mcp"
    root_key = None if spec.scope in {"custom", "global"} else spec.root_key
    try:
        raw_text = target_path.read_text(encoding="utf-8")
        is_toml = (
            spec.root_key == McpTargetFormat.CODEX_TOML or target_path.suffix.lower() == ".toml"
        )
        if is_toml:
            updated_text, status = remove_magallan_mcp_toml(
                raw_text,
                config_label=spec.config_path,
                delete_if_empty=delete_empty,
            )
        else:
            updated_text, status = remove_magallan_mcp_json(
                raw_text,
                root_key=root_key,
                config_label=spec.config_path,
                delete_if_empty=delete_empty,
            )
        if status == "unchanged":
            return None
        if not dry_run:
            if status == "removed":
                target_path.unlink()
            else:
                atomic_write_text(target_path, updated_text)
        return InitActionOutcome(
            label=spec.label,
            path=spec.config_path,
            kind="mcp",
            status=status,
            editor_name=spec.editor_name,
        )
    except (ConfigurationError, OSError) as exc:
        return InitActionOutcome(
            label=spec.label,
            path=spec.config_path,
            kind="mcp",
            status="failed",
            detail=str(exc),
            editor_name=spec.editor_name,
        )


def _apply_uninit_rule_target(
    label: str,
    rule_path: Path,
    *,
    dry_run: bool,
) -> InitActionOutcome | None:
    posix_path = rule_path.as_posix()
    if rule_path.is_symlink() or rule_path.is_dir():
        return InitActionOutcome(
            label=label,
            path=posix_path,
            kind="rules",
            status="failed",
            detail="Refusing symlink or directory rule target.",
        )
    if not rule_path.is_file():
        return None
    try:
        raw_text = rule_path.read_text(encoding="utf-8")
        updated_text, status = remove_magallan_rule_block(raw_text)
        if status == "unchanged":
            return None
        if not dry_run:
            if status == "removed":
                rule_path.unlink()
            else:
                atomic_write_text(rule_path, updated_text)
        return InitActionOutcome(label=label, path=posix_path, kind="rules", status=status)
    except OSError as exc:
        return InitActionOutcome(
            label=label, path=posix_path, kind="rules", status="failed", detail=str(exc)
        )


def apply_magallan_uninit(options: UninitRunOptions) -> UninitPlanResult:
    """Disconnect one codebase (keeping other active repos working) or all repos with --all."""
    verified_root = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    if options.custom_config_path is None:
        removed_ws, remaining_ws = unregister_connected_workspaces(
            verified_root,
            remove_all=options.include_all,
            dry_run=options.dry_run,
            data_dir_override=options.data_dir_override,
            home_dir=options.home_dir,
        )
    else:
        removed_ws, remaining_ws = (), ()
    disconnect_globals = options.include_all or (bool(removed_ws) and not remaining_ws)
    outcomes: list[InitActionOutcome] = []
    for spec in _resolve_uninit_mcp_targets(
        options, verified_root, include_globals=disconnect_globals
    ):
        outcome = _apply_uninit_mcp_target(spec, dry_run=options.dry_run)
        if outcome is not None:
            outcomes.append(outcome)
    if options.custom_config_path is None:
        rule_targets = discover_project_rule_targets(
            verified_root,
            project_only=not disconnect_globals,
            home_dir=options.home_dir,
            env=options.env_override,
        )
        for label, rule_path in rule_targets:
            outcome = _apply_uninit_rule_target(label, rule_path, dry_run=options.dry_run)
            if outcome is not None:
                outcomes.append(outcome)
    return UninitPlanResult(
        workspace_root=verified_root.as_posix(),
        include_all=options.include_all,
        dry_run=options.dry_run,
        disconnected_workspaces=removed_ws,
        remaining_workspaces=remaining_ws,
        actions=tuple(outcomes),
    )


__all__ = ["UninitRunOptions", "apply_magallan_uninit"]
