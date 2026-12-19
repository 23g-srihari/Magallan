"""Lightweight FastMCP stdio server exposing all 8 zoom levels and live index status."""

import logging
import sys
from collections.abc import Callable
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from magallan.app.mcp_workspace import McpWorkspaceRuntime, format_mcp_tool_error
from magallan.errors import MagallanError

MAGALLAN_MCP_INSTRUCTIONS = (
    "Prefer Magallan MCP tools BEFORE running built-in grep or reading whole files. "
    "Start with get_repo_overview for architecture, get_skeleton for file outlines, "
    "search_code for targeted functions (or locations_only=True for file:line hits), "
    "get_symbol_deps for call traces/impact/tests, get_symbol for exact bodies, and "
    "get_recent_changes for git diffs. Use editor read/edit tools only for the exact "
    "file_path:start-end lines returned by Magallan. "
    "If index_status or any tool reports the workspace is not indexed yet, DO NOT run "
    "indexing automatically — ask the user first to choose Fast vs Smart mode. "
    "Always ask with options before running rebuild, remove, restore, or uninit."
)


def _call_mcp_op(action_fn: Callable[[], str]) -> str:
    try:
        return action_fn()
    except (MagallanError, ValueError) as exc:
        raise ToolError(format_mcp_tool_error(exc)) from exc


def _register_zoom_tools(server: FastMCP, runtime: McpWorkspaceRuntime) -> None:
    @server.tool(
        description=(
            "Zoom 1 & 2: Summarize whole repository architecture, entrypoints, and "
            "subsystems, or pass optional folder path to zoom into one service."
        )
    )
    def get_repo_overview(path: str = "", max_tokens: int = 3000, workspace_root: str = "") -> str:
        return _call_mcp_op(
            lambda: runtime.get_repo_overview(
                path=path, max_tokens=max_tokens, workspace_root=workspace_root
            )
        )

    @server.tool(
        description=(
            "Zoom 3: Return collapsed '...' file skeleton with imports, signatures, and "
            "edges (~85% fewer tokens than reading the raw file)."
        )
    )
    def get_skeleton(file_path: str, max_tokens: int = 1500, workspace_root: str = "") -> str:
        return _call_mcp_op(
            lambda: runtime.get_skeleton(
                file_path=file_path, max_tokens=max_tokens, workspace_root=workspace_root
            )
        )

    @server.tool(
        description=(
            "Zoom 4: Trace symbol call flow and inheritance. direction='both' shows "
            "dependencies and callers; direction='impact' shows blast radius & covering tests."
        )
    )
    def get_symbol_deps(
        symbol_name: str,
        direction: str = "both",
        max_depth: int = 2,
        max_tokens: int = 3000,
        workspace_root: str = "",
    ) -> str:
        return _call_mcp_op(
            lambda: runtime.get_symbol_deps(
                symbol_name=symbol_name,
                direction=direction,
                max_depth=max_depth,
                max_tokens=max_tokens,
                workspace_root=workspace_root,
            )
        )

    @server.tool(
        description=(
            "Zoom 5: Fetch the exact intact implementation (signature, docstring, body) "
            "of a named function, method, or class."
        )
    )
    def get_symbol(symbol_name: str, max_tokens: int = 3000, workspace_root: str = "") -> str:
        return _call_mcp_op(
            lambda: runtime.get_symbol(
                symbol_name=symbol_name, max_tokens=max_tokens, workspace_root=workspace_root
            )
        )


def _register_search_and_status_tools(server: FastMCP, runtime: McpWorkspaceRuntime) -> None:
    @server.tool(
        description=(
            "Zoom 6 & 7: Hybrid semantic/BM25 search packing exact symbols and skeletons "
            "within max_tokens. Set locations_only=True for fast repo-wide file:line hits."
        )
    )
    def search_code(
        query: str,
        max_tokens: int = 3000,
        locations_only: bool = False,
        workspace_root: str = "",
    ) -> str:
        return _call_mcp_op(
            lambda: runtime.search_code(
                query=query,
                max_tokens=max_tokens,
                locations_only=locations_only,
                workspace_root=workspace_root,
            )
        )

    @server.tool(
        description=(
            "Zoom 8: Map uncommitted or recent git diffs directly to touched AST symbols "
            "and their covering tests."
        )
    )
    def get_recent_changes(
        since: str = "", max_tokens: int = 3000, workspace_root: str = ""
    ) -> str:
        return _call_mcp_op(
            lambda: runtime.get_recent_changes(
                since=since, max_tokens=max_tokens, workspace_root=workspace_root
            )
        )

    @server.tool(
        description=(
            "Report index health, indexed file/symbol/vector counts, active mode "
            "(Instant vs Short-Card AI), and pause/resume checkpoint status."
        )
    )
    def index_status(workspace_root: str = "") -> str:
        return _call_mcp_op(lambda: runtime.index_status(workspace_root=workspace_root))


def create_mcp_server(runtime: McpWorkspaceRuntime) -> FastMCP:
    """Construct a FastMCP server wired to all 7 Magallan code intelligence tools."""
    server = FastMCP(
        name="magallan",
        instructions=MAGALLAN_MCP_INSTRUCTIONS,
        log_level="ERROR",
    )
    _register_zoom_tools(server, runtime)
    _register_search_and_status_tools(server, runtime)
    return server


def configure_stdio_streams() -> None:
    """Bind logging strictly to stderr and enforce UTF-8 stdio encoding on Windows."""
    logging.basicConfig(
        level=logging.WARNING,
        stream=sys.stderr,
        force=True,
        format="%(levelname)s %(name)s: %(message)s",
    )
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except OSError:
                continue


def serve_mcp_stdio(workspace_root: Path | None = None, *, local: bool = False) -> int:
    """Start Magallan FastMCP over stdio transport using AppData (default) or --local DB."""
    configure_stdio_streams()
    with McpWorkspaceRuntime(default_root=workspace_root) as runtime:
        runtime.configure_auto_index(use_global_storage=not local)
        server = create_mcp_server(runtime)
        server.run(transport="stdio")
    return 0
