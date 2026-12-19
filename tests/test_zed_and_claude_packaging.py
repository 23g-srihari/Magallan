"""Regression checks for Zed extension and Claude Code plugin manifests."""

import json
import tomllib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ZED_DIR = PROJECT_ROOT / "packages" / "zed-extension"
CLAUDE_DIR = PROJECT_ROOT / "packages" / "claude-plugin"


def test_zed_extension_manifest_and_cargo_match_version() -> None:
    """Verify Zed extension.toml, Cargo.toml, Rust source, and docs match version -> pass."""
    pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    expected_version = pyproject["project"]["version"]
    ext_toml = tomllib.loads((ZED_DIR / "extension.toml").read_text(encoding="utf-8"))
    cargo_toml = tomllib.loads((ZED_DIR / "Cargo.toml").read_text(encoding="utf-8"))

    assert ext_toml["id"] == "magallan-mcp"
    assert ext_toml["version"] == expected_version
    assert "magallan" in ext_toml["context_servers"]
    assert cargo_toml["package"]["version"] == expected_version
    assert "cdylib" in cargo_toml["lib"]["crate-type"]
    assert (ZED_DIR / "src" / "lib.rs").is_file()
    assert (ZED_DIR / "LICENSE").is_file()
    assert (ZED_DIR / "README.md").is_file()


def test_claude_code_plugin_and_marketplace_manifests_match_version() -> None:
    """Verify Claude Code plugin, marketplace, MCP config, skills, and commands -> pass."""
    pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    expected_version = pyproject["project"]["version"]

    marketplace = json.loads(
        (PROJECT_ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
    )
    plugin = json.loads((CLAUDE_DIR / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    mcp_cfg = json.loads((CLAUDE_DIR / ".mcp.json").read_text(encoding="utf-8"))

    assert marketplace["plugins"][0]["name"] == "magallan-mcp"
    assert marketplace["plugins"][0]["version"] == expected_version
    assert marketplace["plugins"][0]["source"] == "./packages/claude-plugin"
    assert plugin["name"] == "magallan-mcp"
    assert plugin["version"] == expected_version
    assert "magallan" in mcp_cfg["mcpServers"]
    assert mcp_cfg["mcpServers"]["magallan"]["command"] == "npx"
    assert (CLAUDE_DIR / "skills" / "magallan" / "SKILL.md").is_file()
    assert (CLAUDE_DIR / "commands" / "overview.md").is_file()
    assert (CLAUDE_DIR / "commands" / "doctor.md").is_file()
    assert (CLAUDE_DIR / "LICENSE").is_file()
    assert (CLAUDE_DIR / "README.md").is_file()
