"""Application orchestration services wiring Magallan ports and domain logic."""

from magallan.app._mcp_root import resolve_safe_codebase_root
from magallan.app.context_packer import ContextPackService
from magallan.app.context_zoom import ContextZoomService
from magallan.app.hybrid_search import HybridSearchService
from magallan.app.indexing_service import IndexingDependencies, IndexingService
from magallan.app.mcp_workspace import McpWorkspaceRuntime

__all__ = [
    "ContextPackService",
    "ContextZoomService",
    "HybridSearchService",
    "IndexingDependencies",
    "IndexingService",
    "McpWorkspaceRuntime",
    "resolve_safe_codebase_root",
]
