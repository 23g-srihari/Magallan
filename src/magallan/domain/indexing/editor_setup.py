"""Pure MCP target contracts, JSON merge rules, and AI harness prompt blocks."""

import json
import re
from collections.abc import Mapping, Sequence
from enum import StrEnum
from pathlib import Path

from pydantic import Field

from magallan.domain.contracts import MagallanContract
from magallan.errors import ConfigurationError

MAGALLAN_RULE_START = "<!-- magallan:start -->"
MAGALLAN_RULE_END = "<!-- magallan:end -->"
CONNECTED_WORKSPACES_FILENAME = "connected.json"
MAGALLAN_RULE_BLOCK_PATTERN = re.compile(
    rf"{re.escape(MAGALLAN_RULE_START)}.*?{re.escape(MAGALLAN_RULE_END)}",
    re.DOTALL,
)

MAGALLAN_RULE_BODY = """## Magallan Code Intelligence

Rule: ALWAYS check Magallan MCP tools BEFORE built-in grep, file-search, or reading whole files.

Route every coding question to the matching tool first:
- Understand the whole codebase or one folder -> `get_repo_overview` (`path=""` or `"folder/..."`)
- Search by feature, concept, or question -> `search_code`
- Find exact `file:line` matches for a name or error -> `search_code(..., locations_only=True)`
- Preview a file's outline without full bodies (~85% fewer tokens) -> `get_skeleton`
- Trace callers, dependencies & tests before editing -> `get_symbol_deps` (`"both"` / `"impact"`)
- Read the exact code of one function or class -> `get_symbol`
- See recent git edits mapped to touched functions & tests -> `get_recent_changes`
- Check whether the repo index is ready/fresh -> `index_status`

Only use raw file read/edit tools on the exact `file_path:start-end` lines returned by Magallan.

Rule: NEVER run `magallan index`, `rebuild`, `remove`, `restore`, or `uninit` automatically.
ALWAYS ask the user first with the available options (Fast vs Smart mode, or
`--keep-backup` vs full delete)."""


class McpTargetFormat(StrEnum):
    """Top-level config key conventions used across standard AI coding editors."""

    MCP_SERVERS = "mcpServers"
    VSCODE_SERVERS = "servers"
    ZED_CONTEXT_SERVERS = "context_servers"
    OPENCODE_MCP = "mcp"
    CODEX_TOML = "mcp_servers"


class McpTargetSpec(MagallanContract):
    """Descriptor for one project, global, or custom editor MCP configuration file."""

    target_id: str
    label: str
    scope: str
    config_path: str
    root_key: McpTargetFormat
    editor_name: str = ""


class InitActionOutcome(MagallanContract):
    """Single file-level outcome reported during magallan init or uninit."""

    label: str
    path: str
    kind: str
    status: str
    detail: str = ""
    editor_name: str = ""


class InitPlanResult(MagallanContract):
    """Complete summary returned after previewing or applying magallan init."""

    workspace_root: str
    command: str
    args: tuple[str, ...] = ()
    dry_run: bool = False
    index_ready: bool = False
    indexed_files: int = Field(default=0, strict=True, ge=0)
    actions: tuple[InitActionOutcome, ...] = ()
    mcp_snippet: str = ""


class UninitPlanResult(MagallanContract):
    """Complete summary returned after previewing or applying magallan uninit."""

    workspace_root: str
    include_all: bool = False
    dry_run: bool = False
    disconnected_workspaces: tuple[str, ...] = ()
    remaining_workspaces: tuple[str, ...] = ()
    actions: tuple[InitActionOutcome, ...] = ()


class ConnectedWorkspacesRegistry(MagallanContract):
    """AppData registry tracking codebases connected via magallan init."""

    workspaces: tuple[str, ...] = ()


def render_magallan_rule_section() -> str:
    """Return the non-destructive HTML-comment-wrapped Magallan AI instruction block."""
    return f"{MAGALLAN_RULE_START}\n{MAGALLAN_RULE_BODY}\n{MAGALLAN_RULE_END}"


def infer_mcp_root_key(
    config_path: Path,
    existing_payload: Mapping[str, object] | None = None,
) -> McpTargetFormat:
    """Infer the standard MCP container key from existing JSON keys or config file path."""
    if existing_payload is not None:
        for fmt in McpTargetFormat:
            if fmt.value in existing_payload:
                return fmt
    lowered_parts = {part.lower() for part in config_path.parts}
    name_lower = config_path.name.lower()
    if name_lower == "config.toml" or config_path.suffix.lower() == ".toml":
        return McpTargetFormat.CODEX_TOML
    if name_lower in {"opencode.json", "opencode.jsonc"}:
        return McpTargetFormat.OPENCODE_MCP
    if name_lower == "settings.json" and ("zed" in lowered_parts or ".zed" in lowered_parts):
        return McpTargetFormat.ZED_CONTEXT_SERVERS
    if name_lower == "mcp.json" and (".vscode" in lowered_parts or "code" in lowered_parts):
        return McpTargetFormat.VSCODE_SERVERS
    return McpTargetFormat.MCP_SERVERS


def build_magallan_server_entry(
    command: str,
    args: Sequence[str],
    root_key: McpTargetFormat,
) -> dict[str, object]:
    """Build the Magallan server JSON entry matching the target editor schema."""
    arg_list = list(args)
    if root_key == McpTargetFormat.OPENCODE_MCP:
        return {"type": "local", "command": [command, *arg_list], "enabled": True}
    if root_key == McpTargetFormat.VSCODE_SERVERS:
        return {"type": "stdio", "command": command, "args": arg_list}
    return {"command": command, "args": arg_list}


def render_universal_mcp_snippet(command: str, args: Sequence[str]) -> str:
    """Render a clean copy-paste MCP JSON block compatible with any standard client."""
    payload = {
        McpTargetFormat.MCP_SERVERS.value: {
            "magallan": build_magallan_server_entry(command, args, McpTargetFormat.MCP_SERVERS)
        }
    }
    return json.dumps(payload, indent=2) + "\n"


def _strip_jsonc_comments(raw_text: str) -> str:
    output: list[str] = []
    idx, total, in_string, escaped = 0, len(raw_text), False, False
    while idx < total:
        char = raw_text[idx]
        next_char = raw_text[idx + 1] if idx + 1 < total else ""
        if in_string:
            output.append(char)
            if char == '"' and not escaped:
                in_string = False
            escaped = (char == "\\") and not escaped
            idx += 1
        elif char == '"':
            in_string, escaped = True, False
            output.append(char)
            idx += 1
        elif char == "/" and next_char == "/":
            newline_pos = raw_text.find("\n", idx)
            idx = total if newline_pos == -1 else newline_pos
        elif char == "/" and next_char == "*":
            close_pos = raw_text.find("*/", idx + 2)
            idx = total if close_pos == -1 else close_pos + 2
        else:
            output.append(char)
            idx += 1
    return "".join(output)


def _strip_trailing_commas(cleaned_text: str) -> str:
    output: list[str] = []
    idx, total, in_string, escaped = 0, len(cleaned_text), False, False
    while idx < total:
        char = cleaned_text[idx]
        if in_string:
            output.append(char)
            if char == '"' and not escaped:
                in_string = False
            escaped = (char == "\\") and not escaped
        elif char == '"':
            in_string, escaped = True, False
            output.append(char)
        elif char == ",":
            look = idx + 1
            while look < total and cleaned_text[look] in " \t\r\n":
                look += 1
            if look >= total or cleaned_text[look] not in "}]":
                output.append(char)
        else:
            output.append(char)
        idx += 1
    return "".join(output)


def _parse_json_object(raw_text: str | None, config_label: str) -> tuple[dict[str, object], bool]:
    if raw_text is None:
        return {}, True
    normalized = _strip_trailing_commas(_strip_jsonc_comments(raw_text.lstrip("\ufeff")))
    if not normalized.strip():
        return {}, False
    try:
        parsed_doc = json.loads(normalized)
    except ValueError as exc:
        raise ConfigurationError(
            f"Invalid JSON in {config_label}: {exc}",
            code="invalid_mcp_json",
        ) from exc
    if not isinstance(parsed_doc, dict):
        raise ConfigurationError(
            f"Expected JSON object at root of {config_label}.",
            code="invalid_mcp_json_root",
        )
    return dict(parsed_doc), False


def merge_magallan_mcp_json(
    raw_text: str | None,
    *,
    command: str,
    args: Sequence[str],
    root_key: McpTargetFormat | None = None,
    config_label: str = "MCP config",
) -> tuple[str, str]:
    """Merge the magallan MCP entry into JSON or JSONC config text cleanly."""
    root_doc, was_missing = _parse_json_object(raw_text, config_label)
    effective_key = (
        root_key if root_key is not None else infer_mcp_root_key(Path(config_label), root_doc)
    )
    section_raw = root_doc.get(effective_key.value)
    if section_raw is None:
        section_map: dict[str, object] = {}
    elif isinstance(section_raw, dict):
        section_map = dict(section_raw)
    else:
        raise ConfigurationError(
            f"Expected JSON object for '{effective_key.value}' in {config_label}.",
            code="invalid_mcp_section",
        )
    desired_entry = build_magallan_server_entry(command, args, effective_key)
    if not was_missing and section_map.get("magallan") == desired_entry:
        return json.dumps(root_doc, indent=2) + "\n", "unchanged"
    section_map["magallan"] = desired_entry
    root_doc[effective_key.value] = section_map
    rendered = json.dumps(root_doc, indent=2) + "\n"
    return rendered, "created" if was_missing else "updated"


def upsert_magallan_rule_block(raw_text: str | None) -> tuple[str, str]:
    """Insert or update only the wrapped Magallan block while keeping existing notes intact."""
    section_text = render_magallan_rule_section()
    if raw_text is None or not raw_text.strip():
        return section_text + "\n", "created"
    existing_norm = raw_text.replace("\r\n", "\n")
    if MAGALLAN_RULE_BLOCK_PATTERN.search(existing_norm):
        replaced = MAGALLAN_RULE_BLOCK_PATTERN.sub(section_text, existing_norm, count=1)
        status = "unchanged" if replaced == existing_norm else "updated"
        return replaced if replaced.endswith("\n") else replaced + "\n", status
    trimmed = existing_norm.rstrip("\n")
    return f"{trimmed}\n\n{section_text}\n", "updated"


def remove_magallan_mcp_json(
    raw_text: str,
    *,
    root_key: McpTargetFormat | None = None,
    config_label: str = "MCP config",
    delete_if_empty: bool = False,
) -> tuple[str, str]:
    """Remove only the magallan MCP entry while keeping sibling servers and settings intact."""
    root_doc, _ = _parse_json_object(raw_text, config_label)
    keys_to_check = (root_key,) if root_key is not None else tuple(McpTargetFormat)
    changed = False
    for fmt in keys_to_check:
        section_raw = root_doc.get(fmt.value)
        if not isinstance(section_raw, dict) or "magallan" not in section_raw:
            continue
        section_map = dict(section_raw)
        del section_map["magallan"]
        if section_map:
            root_doc[fmt.value] = section_map
        else:
            del root_doc[fmt.value]
        changed = True
    if not changed:
        return raw_text, "unchanged"
    if delete_if_empty and not root_doc:
        return "", "removed"
    return json.dumps(root_doc, indent=2) + "\n", "updated"


def remove_magallan_rule_block(raw_text: str) -> tuple[str, str]:
    """Remove only the wrapped Magallan block while preserving any other user instructions."""
    normalized = raw_text.replace("\r\n", "\n")
    if not MAGALLAN_RULE_BLOCK_PATTERN.search(normalized):
        return raw_text, "unchanged"
    stripped = MAGALLAN_RULE_BLOCK_PATTERN.sub("", normalized).strip()
    if not stripped:
        return "", "removed"
    cleaned = re.sub(r"\n{3,}", "\n\n", stripped)
    return cleaned + "\n", "updated"


__all__ = [
    "CONNECTED_WORKSPACES_FILENAME",
    "MAGALLAN_RULE_BODY",
    "MAGALLAN_RULE_END",
    "MAGALLAN_RULE_START",
    "ConnectedWorkspacesRegistry",
    "InitActionOutcome",
    "InitPlanResult",
    "McpTargetFormat",
    "McpTargetSpec",
    "UninitPlanResult",
    "build_magallan_server_entry",
    "infer_mcp_root_key",
    "merge_magallan_mcp_json",
    "remove_magallan_mcp_json",
    "remove_magallan_rule_block",
    "render_magallan_rule_section",
    "render_universal_mcp_snippet",
    "upsert_magallan_rule_block",
]
