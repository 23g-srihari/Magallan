"""Atomic editor MCP config, readiness check, and AI instruction writer for magallan init."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem._connected_store import register_connected_workspace
from magallan.adapters.filesystem._editor_targets import (
    atomic_write_text,
    discover_installed_global_targets,
    discover_project_mcp_targets,
    discover_project_rule_targets,
    resolve_magallan_command,
    validate_init_workspace,
)
from magallan.adapters.storage.app_data import resolve_workspace_storage_settings
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.domain.indexing import (
    InitActionOutcome,
    InitPlanResult,
    McpTargetFormat,
    McpTargetSpec,
    infer_mcp_root_key,
    merge_magallan_mcp_json,
    merge_magallan_mcp_toml,
    render_universal_mcp_snippet,
    upsert_magallan_rule_block,
)
from magallan.errors import ConfigurationError


@dataclass(frozen=True, slots=True)
class InitRunOptions:
    """Bundled options controlling workspace targeting and dry-run/print behavior."""

    workspace_root: Path
    use_local: bool = False
    project_only: bool = False
    dry_run: bool = False
    write_rules: bool = True
    print_only: bool = False
    custom_config_path: Path | None = None
    home_dir: Path | None = None
    env_override: Mapping[str, str] | None = None
    executable_override: str | None = None
    data_dir_override: Path | None = None


def _check_index_readiness(options: InitRunOptions, verified_root: Path) -> tuple[bool, int]:
    settings, _, db_path = resolve_workspace_storage_settings(
        verified_root,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    health = inspect_db_readonly(db_path, settings)
    ready = health.db_exists and health.is_healthy and health.total_files > 0
    return ready, health.total_files if ready else 0


def _apply_mcp_target(
    spec: McpTargetSpec,
    command: str,
    args: Sequence[str],
    *,
    dry_run: bool,
) -> InitActionOutcome:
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
    try:
        raw_text = target_path.read_text(encoding="utf-8") if target_path.is_file() else None
        is_toml = (
            spec.root_key == McpTargetFormat.CODEX_TOML or target_path.suffix.lower() == ".toml"
        )
        if is_toml:
            updated_text, status = merge_magallan_mcp_toml(
                raw_text,
                command=command,
                args=args,
                config_label=spec.config_path,
            )
        else:
            updated_text, status = merge_magallan_mcp_json(
                raw_text,
                command=command,
                args=args,
                root_key=None if spec.scope == "custom" else spec.root_key,
                config_label=spec.config_path,
            )
        if not dry_run and status in {"created", "updated"}:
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


def _apply_rule_target(label: str, rule_path: Path, *, dry_run: bool) -> InitActionOutcome:
    posix_path = rule_path.as_posix()
    if rule_path.is_symlink() or rule_path.is_dir():
        return InitActionOutcome(
            label=label,
            path=posix_path,
            kind="rules",
            status="failed",
            detail="Refusing symlink or directory rule target.",
        )
    try:
        raw_text = rule_path.read_text(encoding="utf-8") if rule_path.is_file() else None
        updated_text, status = upsert_magallan_rule_block(raw_text)
        if not dry_run and status in {"created", "updated"}:
            atomic_write_text(rule_path, updated_text)
        return InitActionOutcome(label=label, path=posix_path, kind="rules", status=status)
    except OSError as exc:
        return InitActionOutcome(
            label=label, path=posix_path, kind="rules", status="failed", detail=str(exc)
        )


def _resolve_mcp_targets(options: InitRunOptions, verified_root: Path) -> tuple[McpTargetSpec, ...]:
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
    targets = list(
        discover_project_mcp_targets(verified_root, allow_create_default=options.project_only)
    )
    if not options.project_only:
        targets.extend(
            discover_installed_global_targets(home_dir=options.home_dir, env=options.env_override)
        )
    return tuple(targets)


def apply_magallan_init(options: InitRunOptions) -> InitPlanResult:
    """Validate workspace, wire scoped MCP configs, check index status, and install rules."""
    verified_root = validate_init_workspace(options.workspace_root, home_dir=options.home_dir)
    command, project_args = resolve_magallan_command(
        verified_root,
        include_workspace=True,
        use_local=options.use_local,
        executable_override=options.executable_override,
    )
    _, global_args = resolve_magallan_command(
        verified_root,
        include_workspace=False,
        use_local=options.use_local,
        executable_override=options.executable_override,
    )
    index_ready, indexed_files = _check_index_readiness(options, verified_root)
    snippet = render_universal_mcp_snippet(command, project_args)
    if options.print_only:
        return InitPlanResult(
            workspace_root=verified_root.as_posix(),
            command=command,
            args=project_args,
            dry_run=True,
            index_ready=index_ready,
            indexed_files=indexed_files,
            mcp_snippet=snippet,
        )
    outcomes: list[InitActionOutcome] = [
        _apply_mcp_target(
            spec,
            command,
            global_args if spec.scope == "global" else project_args,
            dry_run=options.dry_run,
        )
        for spec in _resolve_mcp_targets(options, verified_root)
    ]
    if options.write_rules:
        rule_targets = discover_project_rule_targets(
            verified_root,
            project_only=options.project_only,
            home_dir=options.home_dir,
            env=options.env_override,
        )
        for label, rule_path in rule_targets:
            outcomes.append(_apply_rule_target(label, rule_path, dry_run=options.dry_run))
    if not options.dry_run and options.custom_config_path is None:
        register_connected_workspace(
            verified_root,
            data_dir_override=options.data_dir_override,
            home_dir=options.home_dir,
            env=options.env_override,
        )
    return InitPlanResult(
        workspace_root=verified_root.as_posix(),
        command=command,
        args=project_args,
        dry_run=options.dry_run,
        index_ready=index_ready,
        indexed_files=indexed_files,
        actions=tuple(outcomes),
        mcp_snippet=snippet,
    )


__all__ = [
    "InitRunOptions",
    "apply_magallan_init",
    "discover_installed_global_targets",
    "discover_project_mcp_targets",
    "discover_project_rule_targets",
    "resolve_magallan_command",
    "validate_init_workspace",
]
