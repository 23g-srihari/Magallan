"""Safe TOML merge, removal, and inspection helpers for Codex MCP config."""

import json
import re
import tomllib
from collections.abc import Sequence

from magallan.errors import ConfigurationError

_HEADER_PATTERN = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")


def _render_codex_magallan_section(command: str, args: Sequence[str]) -> str:
    cmd_toml = json.dumps(command)
    args_toml = json.dumps(list(args))
    return f"[mcp_servers.magallan]\ncommand = {cmd_toml}\nargs = {args_toml}\n"


def _strip_magallan_toml_sections(normalized_text: str) -> tuple[str, bool]:
    kept_lines: list[str] = []
    skipping = False
    removed_any = False
    for line in normalized_text.splitlines(keepends=True):
        header_match = _HEADER_PATTERN.match(line)
        if header_match:
            section_name = header_match.group(1).strip().strip('"').strip("'")
            if section_name == "mcp_servers.magallan" or section_name.startswith(
                "mcp_servers.magallan."
            ):
                skipping = True
                removed_any = True
                continue
            skipping = False
        if not skipping:
            kept_lines.append(line)
    cleaned = "".join(kept_lines).rstrip()
    return (cleaned + "\n" if cleaned else ""), removed_any


def _parse_toml_doc(raw_text: str | None, config_label: str) -> tuple[dict[str, object], bool]:
    if raw_text is None:
        return {}, True
    stripped = raw_text.lstrip("\ufeff")
    if not stripped.strip():
        return {}, False
    try:
        parsed = tomllib.loads(stripped)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigurationError(
            f"Invalid TOML in {config_label}: {exc}",
            code="invalid_mcp_toml",
        ) from exc
    return dict(parsed), False


def merge_magallan_mcp_toml(
    raw_text: str | None,
    *,
    command: str,
    args: Sequence[str],
    config_label: str = "Codex config.toml",
) -> tuple[str, str]:
    """Merge [mcp_servers.magallan] into Codex config.toml preserving other settings."""
    parsed_doc, was_missing = _parse_toml_doc(raw_text, config_label)
    servers_raw = parsed_doc.get("mcp_servers")
    if servers_raw is not None and not isinstance(servers_raw, dict):
        raise ConfigurationError(
            f"Expected [mcp_servers] table in {config_label}.",
            code="invalid_mcp_section",
        )
    desired = {"command": command, "args": list(args)}
    if not was_missing and isinstance(servers_raw, dict) and servers_raw.get("magallan") == desired:
        existing = raw_text if raw_text is not None else ""
        return existing, "unchanged"

    block = _render_codex_magallan_section(command, args)
    base_text, _ = _strip_magallan_toml_sections((raw_text or "").replace("\r\n", "\n"))
    rendered = f"{base_text.rstrip()}\n\n{block}" if base_text.strip() else block
    return rendered, "created" if was_missing else "updated"


def remove_magallan_mcp_toml(
    raw_text: str,
    *,
    config_label: str = "Codex config.toml",
    delete_if_empty: bool = False,
) -> tuple[str, str]:
    """Remove only [mcp_servers.magallan] from Codex config.toml cleanly."""
    _parse_toml_doc(raw_text, config_label)
    cleaned, removed = _strip_magallan_toml_sections(raw_text.replace("\r\n", "\n"))
    if not removed:
        return raw_text, "unchanged"
    if delete_if_empty and not cleaned.strip():
        return "", "removed"
    return cleaned, "updated"


def is_magallan_configured_in_toml(raw_text: str) -> bool:
    """Return True when Codex TOML text configures an mcp_servers.magallan table."""
    try:
        parsed = tomllib.loads(raw_text.lstrip("\ufeff"))
    except tomllib.TOMLDecodeError:
        return "[mcp_servers.magallan]" in raw_text
    servers = parsed.get("mcp_servers")
    return isinstance(servers, dict) and "magallan" in servers
