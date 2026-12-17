"""Regression checks for PyPI metadata, public package exports, and hygiene."""

import importlib.metadata
import tomllib
from pathlib import Path

import pytest

import magallan
from magallan.__main__ import main as cli_main

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_metadata_is_pypi_ready_and_cleanly_ignored() -> None:
    """Verify PyPI metadata fields, SPDX license, and ignored build directories -> pass."""
    parsed = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = parsed["project"]
    assert project["name"] == "magallan-mcp"
    assert project["version"]
    assert project["readme"] == "README.md"
    assert project["license"] == "MIT"
    assert project["license-files"] == ["LICENSE"]
    assert project["authors"]
    assert len(project["keywords"]) >= 4
    assert any("Programming Language :: Python :: 3.11" in c for c in project["classifiers"])
    assert project["scripts"]["magallan"] == "magallan.__main__:main"
    assert (PROJECT_ROOT / "README.md").is_file()
    assert (PROJECT_ROOT / "LICENSE").is_file()
    ignored = {
        line.strip()
        for line in (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    }
    assert {"build/", "dist/", "*.egg-info/"}.issubset(ignored)


def test_public_package_exports_and_cli_entrypoint_are_wired(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify public library exports and module CLI entrypoint -> return 0 cleanly."""
    assert callable(cli_main)
    assert importlib.metadata.version("magallan-mcp")
    for symbol in magallan.__all__:
        assert hasattr(magallan, symbol)
    assert cli_main(["version"]) == 0
    assert "magallan-mcp" in capsys.readouterr().out
