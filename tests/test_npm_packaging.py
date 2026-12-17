"""Regression checks for npm package metadata, version parity, and clean tarball rules."""

import json
import tomllib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
NPM_DIR = PROJECT_ROOT / "packages" / "npm"


def test_npm_package_manifest_matches_pyproject_and_whitelists_files() -> None:
    """Verify npm package.json version, bins, and clean file whitelist -> pass."""
    pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pkg = json.loads((NPM_DIR / "package.json").read_text(encoding="utf-8"))

    assert pkg["name"] == pyproject["project"]["name"] == "magallan-mcp"
    assert pkg["version"] == pyproject["project"]["version"]
    assert pkg["license"] == "MIT"
    assert pkg["bin"]["magallan"] == "bin/magallan.js"
    assert pkg["bin"]["magallan-mcp"] == "bin/magallan.js"
    assert set(pkg["files"]) == {"bin/", "lib/", "README.md", "LICENSE"}
    assert (NPM_DIR / "bin" / "magallan.js").is_file()
    assert (NPM_DIR / "lib" / "launcher.js").is_file()
    assert (NPM_DIR / "README.md").is_file()
    assert (NPM_DIR / "LICENSE").is_file()
