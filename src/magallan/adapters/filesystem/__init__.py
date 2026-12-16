"""Safe filesystem adapters for workspace scanning and ignore-aware discovery."""

from magallan.adapters.filesystem.editor_config import (
    InitRunOptions,
    apply_magallan_init,
    discover_installed_global_targets,
    discover_project_mcp_targets,
    discover_project_rule_targets,
    resolve_magallan_command,
    validate_init_workspace,
)
from magallan.adapters.filesystem.editor_uninit import (
    UninitRunOptions,
    apply_magallan_uninit,
)
from magallan.adapters.filesystem.preflight_scanner import (
    PreflightScanSummary,
    preflight_scan_workspace,
)
from magallan.adapters.filesystem.workspace_scanner import SafeWorkspaceScanner
from magallan.adapters.filesystem.workspace_watcher import (
    DebouncedWorkspaceWatcher,
    filter_watchable_paths,
)

__all__ = [
    "DebouncedWorkspaceWatcher",
    "InitRunOptions",
    "PreflightScanSummary",
    "SafeWorkspaceScanner",
    "UninitRunOptions",
    "apply_magallan_init",
    "apply_magallan_uninit",
    "discover_installed_global_targets",
    "discover_project_mcp_targets",
    "discover_project_rule_targets",
    "filter_watchable_paths",
    "preflight_scan_workspace",
    "resolve_magallan_command",
    "validate_init_workspace",
]
