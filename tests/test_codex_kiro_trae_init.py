"""Exhaustive tests for Codex TOML, Kiro, and Trae init, uninit, and doctor detection."""

import json
import tomllib
from pathlib import Path

from magallan.adapters.filesystem import InitRunOptions, apply_magallan_init
from magallan.adapters.filesystem.editor_uninit import UninitRunOptions, apply_magallan_uninit
from magallan.app.doctor_command import DoctorCommandOptions, run_workspace_doctor
from magallan.domain.indexing import merge_magallan_mcp_toml, remove_magallan_mcp_toml


def test_codex_toml_merge_and_remove_preserves_comments_and_siblings() -> None:
    """Verify Codex TOML merge and uninit preserve comments and sibling servers -> pass."""
    existing = (
        '# User Codex settings\nmodel = "o4-mini"\n\n'
        '[mcp_servers.other]\ncommand = "node"\nargs = ["server.js"]\n'
    )
    merged, status = merge_magallan_mcp_toml(
        existing,
        command="C:/tools/magallan.exe",
        args=["serve", "--workspace", "C:/repo"],
        config_label="config.toml",
    )
    assert status == "updated"
    assert "# User Codex settings" in merged
    parsed = tomllib.loads(merged)
    assert parsed["model"] == "o4-mini"
    assert parsed["mcp_servers"]["other"]["command"] == "node"
    assert parsed["mcp_servers"]["magallan"]["command"] == "C:/tools/magallan.exe"

    _, repeat_status = merge_magallan_mcp_toml(
        merged,
        command="C:/tools/magallan.exe",
        args=["serve", "--workspace", "C:/repo"],
        config_label="config.toml",
    )
    assert repeat_status == "unchanged"

    cleaned, rem_status = remove_magallan_mcp_toml(merged, config_label="config.toml")
    assert rem_status == "updated"
    assert "magallan" not in tomllib.loads(cleaned)["mcp_servers"]
    assert tomllib.loads(cleaned)["mcp_servers"]["other"]["command"] == "node"


def test_init_doctor_and_uninit_support_codex_kiro_and_trae(tmp_path: Path) -> None:
    """Verify init, doctor, and uninit wire Codex, Kiro, and Trae cleanly -> pass."""
    repo = tmp_path / "polyrepo"
    home = tmp_path / "home"
    repo.mkdir()
    (repo / "app.py").write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")
    (home / ".codex").mkdir(parents=True)
    (home / ".kiro").mkdir(parents=True)
    (home / ".trae").mkdir(parents=True)
    (home / ".codex" / "config.toml").write_text('model = "gpt-5"\n', encoding="utf-8")

    init_plan = apply_magallan_init(
        InitRunOptions(
            workspace_root=repo,
            home_dir=home,
            data_dir_override=tmp_path / "appdata",
            executable_override="magallan",
        )
    )
    connected = {
        a.editor_name for a in init_plan.actions if a.kind == "mcp" and a.status != "failed"
    }
    assert {"Codex", "Kiro", "Trae"}.issubset(connected)
    assert "magallan" in tomllib.loads((home / ".codex" / "config.toml").read_text())["mcp_servers"]
    assert (
        "magallan"
        in json.loads((home / ".kiro" / "settings" / "mcp.json").read_text())["mcpServers"]
    )
    assert "magallan" in json.loads((home / ".trae" / "mcp.json").read_text())["mcpServers"]
    assert (home / ".codex" / "AGENTS.md").is_file()

    doc = run_workspace_doctor(
        DoctorCommandOptions(
            workspace_root=repo,
            home_dir=home,
            data_dir_override=tmp_path / "appdata",
        )
    )
    editors_check = next(chk for chk in doc.checks if chk.key == "editors")
    for name in ("Codex", "Kiro", "Trae"):
        assert name in editors_check.summary

    uninit_res = apply_magallan_uninit(
        UninitRunOptions(
            workspace_root=repo,
            include_all=True,
            home_dir=home,
            data_dir_override=tmp_path / "appdata",
        )
    )
    assert any(a.editor_name == "Codex" and a.status == "updated" for a in uninit_res.actions)
    assert "mcp_servers" not in tomllib.loads((home / ".codex" / "config.toml").read_text())
