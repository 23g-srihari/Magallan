"""Safe filesystem adapters for workspace scanning and ignore-aware discovery."""

from magallan.adapters.filesystem.workspace_scanner import SafeWorkspaceScanner
from magallan.adapters.filesystem.workspace_watcher import (
    DebouncedWorkspaceWatcher,
    filter_watchable_paths,
)

__all__ = [
    "DebouncedWorkspaceWatcher",
    "SafeWorkspaceScanner",
    "filter_watchable_paths",
]
