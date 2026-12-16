"""Application orchestration services wiring Magallan ports and domain logic."""

from magallan.app._mcp_root import resolve_safe_codebase_root
from magallan.app._zoom_cli import (
    ZoomCliOptions,
    ZoomCliOutcome,
    ZoomCliStatus,
    run_overview_cli,
    run_service_cli,
)
from magallan.app._zoom_cli_details import run_impact_cli, run_outline_cli, run_show_cli
from magallan.app._zoom_cli_search import run_changes_cli, run_search_cli, run_where_cli
from magallan.app.backup_command import (
    BackupCommandOptions,
    backup_workspace,
    delete_workspace_backup,
)
from magallan.app.compact_command import CompactCommandOptions, compact_workspace
from magallan.app.context_packer import ContextPackService
from magallan.app.context_zoom import ContextZoomService
from magallan.app.doctor_command import DoctorCommandOptions, run_workspace_doctor
from magallan.app.hybrid_search import HybridSearchService
from magallan.app.index_command import (
    IndexCommandOptions,
    execute_workspace_index,
    plan_workspace_index,
)
from magallan.app.indexing_service import IndexingDependencies, IndexingService
from magallan.app.mcp_workspace import McpWorkspaceRuntime
from magallan.app.pause_command import PauseCommandOptions, pause_workspace
from magallan.app.rebuild_command import (
    RebuildCommandOptions,
    execute_workspace_rebuild,
    plan_workspace_rebuild,
)
from magallan.app.remove_command import RemoveCommandOptions, remove_workspace_indexes
from magallan.app.restore_command import RestoreCommandOptions, restore_workspace
from magallan.app.resume_command import ResumeCommandOptions, resume_workspace
from magallan.app.status_command import StatusCommandOptions, get_workspace_status
from magallan.app.sync_command import SyncCommandOptions, sync_workspace
from magallan.app.watch_command import WatchCommandOptions, watch_workspace

__all__ = [
    "BackupCommandOptions",
    "CompactCommandOptions",
    "ContextPackService",
    "ContextZoomService",
    "DoctorCommandOptions",
    "HybridSearchService",
    "IndexCommandOptions",
    "IndexingDependencies",
    "IndexingService",
    "McpWorkspaceRuntime",
    "PauseCommandOptions",
    "RebuildCommandOptions",
    "RemoveCommandOptions",
    "RestoreCommandOptions",
    "ResumeCommandOptions",
    "StatusCommandOptions",
    "SyncCommandOptions",
    "WatchCommandOptions",
    "ZoomCliOptions",
    "ZoomCliOutcome",
    "ZoomCliStatus",
    "backup_workspace",
    "compact_workspace",
    "delete_workspace_backup",
    "execute_workspace_index",
    "execute_workspace_rebuild",
    "get_workspace_status",
    "pause_workspace",
    "plan_workspace_index",
    "plan_workspace_rebuild",
    "remove_workspace_indexes",
    "resolve_safe_codebase_root",
    "restore_workspace",
    "resume_workspace",
    "run_changes_cli",
    "run_impact_cli",
    "run_outline_cli",
    "run_overview_cli",
    "run_search_cli",
    "run_service_cli",
    "run_show_cli",
    "run_where_cli",
    "run_workspace_doctor",
    "sync_workspace",
    "watch_workspace",
]
