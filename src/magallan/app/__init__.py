"""Application orchestration services wiring Magallan ports and domain logic."""

from magallan.app._mcp_root import resolve_safe_codebase_root
from magallan.app.context_packer import ContextPackService
from magallan.app.context_zoom import ContextZoomService
from magallan.app.hybrid_search import HybridSearchService
from magallan.app.index_command import (
    IndexCommandOptions,
    execute_workspace_index,
    plan_workspace_index,
)
from magallan.app.indexing_service import IndexingDependencies, IndexingService
from magallan.app.mcp_workspace import McpWorkspaceRuntime

__all__ = [
    "ContextPackService",
    "ContextZoomService",
    "HybridSearchService",
    "IndexCommandOptions",
    "IndexingDependencies",
    "IndexingService",
    "McpWorkspaceRuntime",
    "execute_workspace_index",
    "plan_workspace_index",
    "resolve_safe_codebase_root",
]
