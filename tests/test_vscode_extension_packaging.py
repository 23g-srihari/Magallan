"""Regression checks for VS Code / Open VSX extension manifest and icons."""

import json
import re
import tomllib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VSC_DIR = PROJECT_ROOT / "packages" / "vscode-extension"


def test_vscode_manifest_commands_icons_and_version_parity() -> None:
    """Verify package.json icons, publisher, version parity, and registered commands -> pass."""
    pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    manifest = json.loads((VSC_DIR / "package.json").read_text(encoding="utf-8"))
    ext_source = (VSC_DIR / "src" / "extension.js").read_text(encoding="utf-8")

    assert manifest["name"] == "magallan-mcp"
    assert manifest["publisher"] == "magallan"
    assert manifest["version"] == pyproject["project"]["version"]
    assert manifest["icon"] == "resources/icon.png"
    assert (VSC_DIR / "resources" / "icon.png").is_file()
    assert (VSC_DIR / "resources" / "magallan-activity-icon.svg").is_file()
    assert (VSC_DIR / "LICENSE").is_file()
    assert (VSC_DIR / "README.md").is_file()
    assert (VSC_DIR / "CHANGELOG.md").is_file()
    assert "23g-srihari/Magallan" in manifest["repository"]["url"]

    declared = {entry["command"] for entry in manifest["contributes"]["commands"]}
    registered = set(re.findall(r'"(magallan\.[a-zA-Z0-9_]+)"\s*:', ext_source))
    assert declared == registered

    lm_source = (VSC_DIR / "src" / "lm_tools.js").read_text(encoding="utf-8")
    declared_tools = {entry["name"] for entry in manifest["contributes"]["languageModelTools"]}
    registered_tools = set(re.findall(r'"(magallan_[a-zA-Z0-9_]+)"', lm_source))
    assert declared_tools == registered_tools
