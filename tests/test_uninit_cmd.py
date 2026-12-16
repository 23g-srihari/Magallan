"""Exhaustive end-to-end and edge-case tests for magallan uninit."""

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from magallan.adapters.filesystem import (
    InitRunOptions,
    UninitRunOptions,
    apply_magallan_init,
    apply_magallan_uninit,
)
from magallan.adapters.filesystem._connected_store import load_connected_workspaces
from magallan.cli import run_cli
from magallan.errors import ConfigurationError


def _seed_repo(repo_root: Path) -> None:
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "main.py").write_text(
        "def main() -> int:\n    return 1\n", encoding="utf-8"
    )


def _isolate_env(tmp_path: Path, monkeypatch: Any) -> tuple[Path, Path, Path]:
    fake_home = tmp_path / "home"
    fake_roaming = tmp_path / "roaming"
    data_home = tmp_path / "appdata"
    fake_home.mkdir(exist_ok=True)
    fake_roaming.mkdir(exist_ok=True)
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.setenv("APPDATA", str(fake_roaming))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake_home / ".config"))
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    return fake_home, fake_roaming, data_home


def test_uninit_empty_and_invalid_workspace_paths(tmp_path: Path, monkeypatch: Any) -> None:
    """Reject missing/broad paths cleanly and exit 0 with zero writes when nothing configured."""
    _isolate_env(tmp_path, monkeypatch)
    err_missing = io.StringIO()
    assert (
        run_cli(
            ["uninit", "--workspace", str(tmp_path / "nope")],
            stdout=io.StringIO(),
            stderr=err_missing,
        )
        == 2
    )
    assert "does not exist" in err_missing.getvalue()

    plain_file = tmp_path / "file.txt"
    plain_file.write_text("hi", encoding="utf-8")
    assert (
        run_cli(
            ["uninit", "--workspace", str(plain_file)], stdout=io.StringIO(), stderr=io.StringIO()
        )
        == 2
    )

    fake_home = tmp_path / "home"
    desktop = fake_home / "Desktop"
    desktop.mkdir(parents=True)
    with pytest.raises(ConfigurationError, match="Desktop"):
        apply_magallan_uninit(UninitRunOptions(workspace_root=desktop, home_dir=fake_home))

    clean_repo = tmp_path / "clean_repo"
    _seed_repo(clean_repo)
    empty_out = io.StringIO()
    assert (
        run_cli(["uninit", "--workspace", str(clean_repo)], stdout=empty_out, stderr=io.StringIO())
        == 0
    )
    assert "Nothing to disconnect" in empty_out.getvalue()


def test_uninit_two_repos_keeps_editors_until_last_repo_removed(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Keep editors active when removing 1 of 2 repos; auto-disconnect when removing the last."""
    fake_home, _, data_home = _isolate_env(tmp_path, monkeypatch)
    (fake_home / ".gemini" / "antigravity").mkdir(parents=True)
    (fake_home / ".config" / "opencode").mkdir(parents=True)
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    _seed_repo(repo_a)
    _seed_repo(repo_b)

    assert (
        run_cli(["init", "--workspace", str(repo_a)], stdout=io.StringIO(), stderr=io.StringIO())
        == 0
    )
    assert (
        run_cli(["init", "--workspace", str(repo_b)], stdout=io.StringIO(), stderr=io.StringIO())
        == 0
    )
    assert not (repo_a / ".mcp.json").exists()
    assert not (repo_a / "AGENTS.md").exists()
    assert len(load_connected_workspaces(data_dir_override=data_home)) == 2

    out_a = io.StringIO()
    assert run_cli(["uninit", "--workspace", str(repo_a)], stdout=out_a, stderr=io.StringIO()) == 0
    text_a = out_a.getvalue()
    assert "Disconnected repo_a (1 other codebase still connected)" in text_a
    assert "magallan uninit --all" in text_a
    ag_cfg = fake_home / ".gemini" / "antigravity" / "mcp_config.json"
    assert "magallan" in json.loads(ag_cfg.read_text(encoding="utf-8"))["mcpServers"]

    out_b = io.StringIO()
    assert run_cli(["uninit", "--workspace", str(repo_b)], stdout=out_b, stderr=io.StringIO()) == 0
    text_b = out_b.getvalue()
    assert "Disconnected repo_b" in text_b
    assert "Disconnected Antigravity, OpenCode" in text_b
    assert "magallan" not in json.loads(ag_cfg.read_text(encoding="utf-8")).get("mcpServers", {})
    assert load_connected_workspaces(data_dir_override=data_home) == ()


def test_uninit_all_disconnects_multiple_repos_jsonc_and_is_idempotent(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Disconnect all registered codebases and global editors with --all keeping sibling config."""
    fake_home, fake_roaming, data_home = _isolate_env(tmp_path, monkeypatch)
    (fake_home / ".gemini" / "antigravity").mkdir(parents=True)
    (fake_home / ".gemini" / "GEMINI.md").write_text("# Personal Gemini Notes\n", encoding="utf-8")
    (fake_home / ".config" / "opencode").mkdir(parents=True)
    (fake_roaming / "Zed").mkdir(parents=True)
    if sys.platform.startswith("win"):
        (fake_roaming / "Zed" / "settings.json").write_text(
            '// Zed user config\n{\n  "theme": "One Dark",\n}\n', encoding="utf-8"
        )
    repo_one = tmp_path / "repo_one"
    repo_two = tmp_path / "repo_two"
    _seed_repo(repo_one)
    _seed_repo(repo_two)
    apply_magallan_init(
        InitRunOptions(workspace_root=repo_one, home_dir=fake_home, data_dir_override=data_home)
    )
    apply_magallan_init(
        InitRunOptions(workspace_root=repo_two, home_dir=fake_home, data_dir_override=data_home)
    )

    all_out = io.StringIO()
    assert (
        run_cli(
            ["uninit", "--workspace", str(repo_one), "--all"],
            stdout=all_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    rendered = all_out.getvalue()
    assert "Magallan Uninit Complete (All)" in rendered
    assert "Disconnected 2 (repo_one, repo_two)" in rendered
    assert "Disconnected Antigravity" in rendered
    assert "OpenCode" in rendered
    assert ".mcp.json" not in rendered
    if sys.platform.startswith("win"):
        zed_doc = json.loads((fake_roaming / "Zed" / "settings.json").read_text(encoding="utf-8"))
        assert zed_doc["theme"] == "One Dark"
        assert "context_servers" not in zed_doc
    assert (fake_home / ".gemini" / "GEMINI.md").read_text(
        encoding="utf-8"
    ).strip() == "# Personal Gemini Notes"
    assert not (fake_home / ".config" / "opencode" / "AGENTS.md").exists()

    again_out = io.StringIO()
    assert (
        run_cli(
            ["uninit", "--workspace", str(repo_one), "--all"],
            stdout=again_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert "Nothing to disconnect" in again_out.getvalue()


def test_uninit_dry_run_custom_config_json_and_broken_isolation(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Support --dry-run preview, --config/--json/--verbose, and isolate broken JSON files."""
    _, _, data_home = _isolate_env(tmp_path, monkeypatch)
    repo_root = tmp_path / "preview_repo"
    _seed_repo(repo_root)
    assert (
        run_cli(
            ["init", "--workspace", str(repo_root), "--project-only"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 0
    )

    dry_out = io.StringIO()
    assert (
        run_cli(
            ["uninit", "--workspace", str(repo_root), "--dry-run"],
            stdout=dry_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert "Preview (--dry-run)" in dry_out.getvalue()
    assert (repo_root / ".mcp.json").is_file()
    assert len(load_connected_workspaces(data_dir_override=data_home)) == 1

    clean_out = io.StringIO()
    assert (
        run_cli(["uninit", "--workspace", str(repo_root)], stdout=clean_out, stderr=io.StringIO())
        == 0
    )
    assert ".mcp.json" not in clean_out.getvalue()
    assert not (repo_root / ".mcp.json").exists()
    assert not (repo_root / "AGENTS.md").exists()

    custom_cfg = tmp_path / "custom.json"
    assert (
        run_cli(
            ["init", "--workspace", str(repo_root), "--config", str(custom_cfg), "--no-rules"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 0
    )
    json_out = io.StringIO()
    assert (
        run_cli(
            ["uninit", "--workspace", str(repo_root), "--config", str(custom_cfg), "--json"],
            stdout=json_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert json.loads(json_out.getvalue())["actions"][0]["status"] == "updated"

    (repo_root / ".vscode").mkdir()
    (repo_root / ".vscode" / "mcp.json").write_text("{broken", encoding="utf-8")
    (repo_root / "AGENTS.md").write_text(
        "<!-- magallan:start -->\nhi\n<!-- magallan:end -->\n", encoding="utf-8"
    )
    err_broken = io.StringIO()
    assert (
        run_cli(["uninit", "--workspace", str(repo_root)], stdout=io.StringIO(), stderr=err_broken)
        == 1
    )
    assert "[failed]" in err_broken.getvalue()
    assert not (repo_root / "AGENTS.md").exists()
