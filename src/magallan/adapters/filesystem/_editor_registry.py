"""Declarative project and global AI editor registry entries for magallan init."""

from dataclasses import dataclass

from magallan.domain.indexing import McpTargetFormat


@dataclass(frozen=True, slots=True)
class GlobalEditorSpec:
    """Declarative global config location and MCP format for an AI coding editor."""

    target_id: str
    editor_name: str
    base_kind: str
    rel_path: str
    root_key: McpTargetFormat
    probe_rel_dir: str | None = None


PROJECT_MCP_CANDIDATES: tuple[tuple[str, str, str, McpTargetFormat, str], ...] = (
    ("project-mcp", "Project MCP (.mcp.json)", "", McpTargetFormat.MCP_SERVERS, ".mcp.json"),
    (
        "project-vscode",
        "VS Code Workspace (.vscode/mcp.json)",
        "VS Code (workspace)",
        McpTargetFormat.VSCODE_SERVERS,
        ".vscode/mcp.json",
    ),
    (
        "project-cursor",
        "Cursor Workspace (.cursor/mcp.json)",
        "Cursor (workspace)",
        McpTargetFormat.MCP_SERVERS,
        ".cursor/mcp.json",
    ),
    (
        "project-zed",
        "Zed Workspace (.zed/settings.json)",
        "Zed (workspace)",
        McpTargetFormat.ZED_CONTEXT_SERVERS,
        ".zed/settings.json",
    ),
    (
        "project-opencode",
        "OpenCode Workspace (opencode.json)",
        "OpenCode (workspace)",
        McpTargetFormat.OPENCODE_MCP,
        "opencode.json",
    ),
    (
        "project-opencode-jsonc",
        "OpenCode Workspace (opencode.jsonc)",
        "OpenCode (workspace)",
        McpTargetFormat.OPENCODE_MCP,
        "opencode.jsonc",
    ),
    (
        "project-antigravity",
        "Antigravity Workspace (.agents/mcp_config.json)",
        "Antigravity (workspace)",
        McpTargetFormat.MCP_SERVERS,
        ".agents/mcp_config.json",
    ),
    (
        "project-gemini",
        "Gemini CLI Workspace (.gemini/settings.json)",
        "Gemini CLI (workspace)",
        McpTargetFormat.MCP_SERVERS,
        ".gemini/settings.json",
    ),
    (
        "project-codex",
        "Codex Workspace (.codex/config.toml)",
        "Codex (workspace)",
        McpTargetFormat.CODEX_TOML,
        ".codex/config.toml",
    ),
    (
        "project-kiro",
        "Kiro Workspace (.kiro/settings/mcp.json)",
        "Kiro (workspace)",
        McpTargetFormat.MCP_SERVERS,
        ".kiro/settings/mcp.json",
    ),
    (
        "project-trae",
        "Trae Workspace (.trae/mcp.json)",
        "Trae (workspace)",
        McpTargetFormat.MCP_SERVERS,
        ".trae/mcp.json",
    ),
)

GLOBAL_EDITOR_REGISTRY: tuple[GlobalEditorSpec, ...] = (
    GlobalEditorSpec(
        "global-antigravity",
        "Antigravity",
        "home",
        ".gemini/antigravity/mcp_config.json",
        McpTargetFormat.MCP_SERVERS,
        ".gemini/antigravity",
    ),
    GlobalEditorSpec(
        "global-antigravity-config",
        "Antigravity",
        "home",
        ".gemini/config/mcp_config.json",
        McpTargetFormat.MCP_SERVERS,
        ".gemini/config",
    ),
    GlobalEditorSpec(
        "global-gemini", "Gemini CLI", "home", ".gemini/settings.json", McpTargetFormat.MCP_SERVERS
    ),
    GlobalEditorSpec(
        "global-cursor",
        "Cursor",
        "home",
        ".cursor/mcp.json",
        McpTargetFormat.MCP_SERVERS,
        ".cursor",
    ),
    GlobalEditorSpec(
        "global-windsurf",
        "Windsurf",
        "home",
        ".codeium/windsurf/mcp_config.json",
        McpTargetFormat.MCP_SERVERS,
        ".codeium/windsurf",
    ),
    GlobalEditorSpec(
        "global-claude-code",
        "Claude Code",
        "home",
        ".claude.json",
        McpTargetFormat.MCP_SERVERS,
        ".claude",
    ),
    GlobalEditorSpec(
        "global-claude-desktop",
        "Claude Desktop",
        "roaming",
        "Claude/claude_desktop_config.json",
        McpTargetFormat.MCP_SERVERS,
        "Claude",
    ),
    GlobalEditorSpec(
        "global-vscode",
        "VS Code",
        "roaming",
        "Code/User/mcp.json",
        McpTargetFormat.VSCODE_SERVERS,
        "Code/User",
    ),
    GlobalEditorSpec(
        "global-zed", "Zed", "zed", "settings.json", McpTargetFormat.ZED_CONTEXT_SERVERS, "."
    ),
    GlobalEditorSpec(
        "global-opencode",
        "OpenCode",
        "config",
        "opencode/opencode.json",
        McpTargetFormat.OPENCODE_MCP,
        "opencode",
    ),
    GlobalEditorSpec(
        "global-codex",
        "Codex",
        "home",
        ".codex/config.toml",
        McpTargetFormat.CODEX_TOML,
        ".codex",
    ),
    GlobalEditorSpec(
        "global-kiro",
        "Kiro",
        "home",
        ".kiro/settings/mcp.json",
        McpTargetFormat.MCP_SERVERS,
        ".kiro",
    ),
    GlobalEditorSpec(
        "global-trae",
        "Trae",
        "home",
        ".trae/mcp.json",
        McpTargetFormat.MCP_SERVERS,
        ".trae",
    ),
)
