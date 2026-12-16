"""Exhaustive end-to-end and edge-case tests for magallan init."""

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from magallan.adapters.filesystem import InitRunOptions, apply_magallan_init
from magallan.adapters.storage import resolve_workspace_storage_settings
from magallan.app import IndexingDependencies, IndexingService
from magallan.cli import run_cli
from magallan.domain.indexing import MAGALLAN_RULE_END, MAGALLAN_RULE_START, IndexingMode
from magallan.errors import ConfigurationError
from tests.test_multicore_and_gpu_burst import _FakeCodeParser


def _seed_sample_repo(repo_root: Path) -> None:
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "app.py").write_text(
        "def main() -> int:\n    return 0\n", encoding="utf-8"
    )


def _isolate_env(tmp_path: Path, monkeypatch: Any) -> tuple[Path, Path]:
    fake_home = tmp_path / "home"
    fake_roaming = tmp_path / "roaming"
    data_home = tmp_path / "appdata"
    fake_home.mkdir(exist_ok=True)
    fake_roaming.mkdir(exist_ok=True)
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.setenv("APPDATA", str(fake_roaming))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake_home / ".config"))
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    return fake_home, fake_roaming


def test_init_rejects_unsafe_missing_and_non_code_workspaces(tmp_path: Path) -> None:
    """Reject missing directories, files, broad personal dirs, and empty folders safely."""
    err_missing = io.StringIO()
    assert (
        run_cli(
            ["init", "--workspace", str(tmp_path / "missing_repo")],
            stdout=io.StringIO(),
            stderr=err_missing,
        )
        == 2
    )
    assert "does not exist" in err_missing.getvalue()

    plain_file = tmp_path / "notes.txt"
    plain_file.write_text("hi", encoding="utf-8")
    err_file = io.StringIO()
    assert (
        run_cli(["init", "--workspace", str(plain_file)], stdout=io.StringIO(), stderr=err_file)
        == 2
    )
    assert "does not exist" in err_file.getvalue()

    empty_dir = tmp_path / "empty_folder"
    empty_dir.mkdir()
    err_empty = io.StringIO()
    assert (
        run_cli(["init", "--workspace", str(empty_dir)], stdout=io.StringIO(), stderr=err_empty)
        == 2
    )
    assert "codebase" in err_empty.getvalue()

    fake_home = tmp_path / "home"
    desktop_dir = fake_home / "Desktop"
    (desktop_dir / "src").mkdir(parents=True)
    (desktop_dir / "src" / "x.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="Desktop"):
        apply_magallan_init(InitRunOptions(workspace_root=desktop_dir, home_dir=fake_home))


def test_init_zero_repo_clutter_no_editors_print_and_project_only(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Leave repo clean by default, report Connected to no editor, and honor --project-only."""
    repo_root = tmp_path / "sample_app"
    _seed_sample_repo(repo_root)
    _isolate_env(tmp_path, monkeypatch)

    print_out = io.StringIO()
    assert (
        run_cli(
            ["init", "--workspace", str(repo_root), "--print", "--local"],
            stdout=print_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert json.loads(print_out.getvalue())["mcpServers"]["magallan"]["args"][-1] == "--local"
    assert not (repo_root / ".mcp.json").exists()

    no_editor_out = io.StringIO()
    assert (
        run_cli(["init", "--workspace", str(repo_root)], stdout=no_editor_out, stderr=io.StringIO())
        == 0
    )
    summary = no_editor_out.getvalue()
    assert "Magallan Init Complete — sample_app" in summary
    assert "Connected to no editor" in summary
    assert "magallan init --print" in summary
    assert not (repo_root / ".mcp.json").exists()
    assert not (repo_root / "AGENTS.md").exists()

    proj_out = io.StringIO()
    assert (
        run_cli(
            ["init", "--workspace", str(repo_root), "--project-only"],
            stdout=proj_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert "Connected to no editor" in proj_out.getvalue()
    assert "Project   : .mcp.json, AGENTS.md" in proj_out.getvalue()
    rules_text = (repo_root / "AGENTS.md").read_text(encoding="utf-8")
    assert MAGALLAN_RULE_START in rules_text
    assert MAGALLAN_RULE_END in rules_text
    for expected_tool in (
        "get_repo_overview",
        "search_code",
        "locations_only=True",
        "get_skeleton",
        "get_symbol_deps",
        "get_symbol",
        "get_recent_changes",
        "index_status",
    ):
        assert expected_tool in rules_text


def test_init_smart_auto_detect_global_and_project_formats_idempotently(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Connect installed editors cleanly with scoped args, global rules, and concise summary."""
    repo_root = tmp_path / "multi_editor_repo"
    _seed_sample_repo(repo_root)
    (repo_root / ".vscode").mkdir()
    (repo_root / ".vscode" / "mcp.json").write_text(
        json.dumps({"servers": {"other": {"command": "echo"}}}), encoding="utf-8"
    )
    (repo_root / "AGENTS.md").write_text("# Team Rules\nKeep tests fast.\n", encoding="utf-8")

    fake_home, fake_roaming = _isolate_env(tmp_path, monkeypatch)
    (fake_home / ".gemini" / "antigravity").mkdir(parents=True)
    (fake_home / ".cursor").mkdir(parents=True)
    (fake_home / ".config" / "opencode").mkdir(parents=True)
    (fake_roaming / "Zed").mkdir(parents=True)
    env_map = {"APPDATA": str(fake_roaming), "XDG_CONFIG_HOME": str(fake_home / ".config")}

    outcome = apply_magallan_init(
        InitRunOptions(
            workspace_root=repo_root,
            home_dir=fake_home,
            env_override=env_map,
            executable_override="C:/bin/magallan.exe",
        )
    )
    assert all(act.status in {"created", "updated"} for act in outcome.actions)
    assert not (repo_root / ".mcp.json").exists()
    vscode_doc = json.loads((repo_root / ".vscode" / "mcp.json").read_text(encoding="utf-8"))
    assert "other" in vscode_doc["servers"]
    assert "--workspace" in vscode_doc["servers"]["magallan"]["args"]

    opencode_doc = json.loads(
        (fake_home / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8")
    )
    assert opencode_doc["mcp"]["magallan"]["enabled"] is True
    assert "--workspace" not in opencode_doc["mcp"]["magallan"]["command"]
    assert (fake_home / ".gemini" / "GEMINI.md").is_file()
    assert (fake_home / ".config" / "opencode" / "AGENTS.md").is_file()
    if sys.platform.startswith("win"):
        zed_doc = json.loads((fake_roaming / "Zed" / "settings.json").read_text(encoding="utf-8"))
        assert zed_doc["context_servers"]["magallan"]["command"] == "C:/bin/magallan.exe"
        assert "--workspace" not in zed_doc["context_servers"]["magallan"]["args"]

    cli_out = io.StringIO()
    assert (
        run_cli(["init", "--workspace", str(repo_root)], stdout=cli_out, stderr=io.StringIO()) == 0
    )
    assert "Connected to VS Code (workspace), Antigravity, Cursor" in cli_out.getvalue()
    assert "C:/" not in cli_out.getvalue()

    verbose_out = io.StringIO()
    assert (
        run_cli(
            ["init", "--workspace", str(repo_root), "--verbose"],
            stdout=verbose_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert "[unchanged]" in verbose_out.getvalue()


def test_init_custom_config_no_rules_corrupt_json_and_cli_json(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Support custom --config/--no-rules, JSON output, and never claim failed editors connected."""
    repo_root = tmp_path / "custom_repo"
    _seed_sample_repo(repo_root)
    _isolate_env(tmp_path, monkeypatch)

    custom_cfg = tmp_path / "custom_editor" / "servers.json"
    json_out = io.StringIO()
    assert (
        run_cli(
            [
                "init",
                "--workspace",
                str(repo_root),
                "--config",
                str(custom_cfg),
                "--no-rules",
                "--json",
            ],
            stdout=json_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    payload = json.loads(json_out.getvalue())
    assert payload["actions"][0]["editor_name"] == "Custom (servers.json)"
    assert not (repo_root / "AGENTS.md").exists()

    broken_repo = tmp_path / "broken_json_repo"
    _seed_sample_repo(broken_repo)
    (broken_repo / ".vscode").mkdir()
    (broken_repo / ".vscode" / "mcp.json").write_text("{broken json", encoding="utf-8")
    out_broken, err_broken = io.StringIO(), io.StringIO()
    assert (
        run_cli(
            ["init", "--workspace", str(broken_repo), "--project-only"],
            stdout=out_broken,
            stderr=err_broken,
        )
        == 1
    )
    assert "[failed]" in err_broken.getvalue()
    assert "Connected to no editor" in out_broken.getvalue()
    assert (broken_repo / ".vscode" / "mcp.json").read_text(encoding="utf-8") == "{broken json"


def test_init_reports_index_readiness_and_jsonc_support(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Warn to index first when unindexed, report count once indexed, and parse JSONC."""
    repo_root = tmp_path / "readiness_repo"
    _seed_sample_repo(repo_root)
    _isolate_env(tmp_path, monkeypatch)
    data_home = tmp_path / "appdata"

    unindexed_out = io.StringIO()
    assert (
        run_cli(
            ["init", "--workspace", str(repo_root)],
            stdout=unindexed_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert "Not indexed yet" in unindexed_out.getvalue()
    assert not (data_home / "indexes").exists()
    assert (data_home / "connected.json").is_file()

    cfg, _, _ = resolve_workspace_storage_settings(repo_root, data_dir_override=data_home)
    deps = IndexingDependencies(parser=_FakeCodeParser(), free_bytes_fn=lambda: 50_000_000_000)
    with IndexingService(repo_root, settings=cfg, deps=deps) as svc:
        svc.index(IndexingMode.INSTANT)

    indexed_out = io.StringIO()
    assert (
        run_cli(
            ["init", "--workspace", str(repo_root)],
            stdout=indexed_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert "Ready (1 files indexed)" in indexed_out.getvalue()

    zed_jsonc = tmp_path / "zed_settings.json"
    zed_jsonc.write_text(
        "// Zed settings\n/* block comment */\n{\n"
        '  "url": "https://zed.dev",\n  "theme": "One Dark",\n}\n',
        encoding="utf-8",
    )
    custom_out = io.StringIO()
    assert (
        run_cli(
            ["init", "--workspace", str(repo_root), "--config", str(zed_jsonc), "--no-rules"],
            stdout=custom_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert "Connected to Custom (zed_settings.json)" in custom_out.getvalue()
    assert json.loads(zed_jsonc.read_text(encoding="utf-8"))["url"] == "https://zed.dev"
