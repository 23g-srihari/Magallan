"""Tests for magallan changes (Zoom 8) and $0.00 CLI Zoom auto-router across all 8 levels."""

import io
import json
import subprocess
from pathlib import Path
from typing import Any

from magallan.adapters.storage import resolve_workspace_storage_settings
from magallan.cli._zoom_router import classify_zoom_prompt
from magallan.cli.app import run_cli


def _cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    code = run_cli(argv, stdout=out, stderr=err, stdin=io.StringIO(""))
    return code, out.getvalue(), err.getvalue()


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def test_changes_guards_non_git_clean_tree_uncommitted_last_commit_and_bad_ref(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard non-git, unindexed, corrupt, invalid refs, clean tree, and map git diffs cleanly."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    plain_repo = tmp_path / "plain_repo"
    (plain_repo / "src").mkdir(parents=True)
    (plain_repo / "src" / "app.py").write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")

    assert _cli(["changes", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    unindexed_code, unindexed_out, _ = _cli(["changes", "--workspace", str(plain_repo)])
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_out
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(plain_repo), "--mode", "fast"])[0] == 0
    non_git_code, _, non_git_err = _cli(["changes", "--workspace", str(plain_repo)])
    assert non_git_code == 2
    assert "not a git repository" in non_git_err

    git_repo = tmp_path / "git_repo"
    (git_repo / "src").mkdir(parents=True)
    (git_repo / "tests").mkdir(parents=True)
    (git_repo / "src" / "auth.py").write_text(
        "def verify_token(tok: str) -> bool:\n    return bool(tok)\n",
        encoding="utf-8",
    )
    (git_repo / "tests" / "test_auth.py").write_text(
        "from src.auth import verify_token\n\n"
        "def test_verify() -> None:\n    assert verify_token('x') is True\n",
        encoding="utf-8",
    )
    _git(git_repo, "init")
    _git(git_repo, "config", "user.email", "dev@example.com")
    _git(git_repo, "config", "user.name", "Dev")
    _git(git_repo, "add", ".")
    _git(git_repo, "commit", "-m", "initial")

    assert _cli(["index", "--workspace", str(git_repo), "--mode", "fast"])[0] == 0

    clean_code, clean_out, _ = _cli(["changes", "--workspace", str(git_repo)])
    assert clean_code == 0
    assert "clean" in clean_out.lower() or "no changes" in clean_out.lower()

    last_code, last_json, _ = _cli(
        ["changes", "--last-commit", "--workspace", str(git_repo), "--json"]
    )
    assert last_code == 0
    assert json.loads(last_json)["status"] == "ok"

    (git_repo / "src" / "auth.py").write_text(
        "def verify_token(tok: str) -> bool:\n    return len(tok) > 2\n",
        encoding="utf-8",
    )
    (git_repo / "src" / "new_extra.py").write_text("x = 1\n", encoding="utf-8")
    dirty_code, dirty_out, _ = _cli(["changes", "--workspace", str(git_repo)])
    assert dirty_code == 0
    assert "src/auth.py" in dirty_out

    bad_ref_code, bad_ref_out, _ = _cli(
        ["changes", "nonexistent_branch_xyz", "--workspace", str(git_repo)]
    )
    assert bad_ref_code == 0
    assert "src/auth.py" not in bad_ref_out

    _, _, db_path = resolve_workspace_storage_settings(git_repo, use_local=False)
    db_path.write_bytes(b"corrupt")
    assert _cli(["changes", "--workspace", str(git_repo)])[0] == 1


def test_zoom_cli_auto_router_classifies_all_8_levels_and_keeps_typo_recovery(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Route unprefixed natural-language prompts across all 8 Zoom levels cleanly."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    assert classify_zoom_prompt("what does this repo do")[0] == "overview"
    assert classify_zoom_prompt("billing service")[0] == "service"
    assert classify_zoom_prompt("outline login.py")[0] == "outline"
    assert classify_zoom_prompt("who calls verify_token")[0] == "impact"
    assert classify_zoom_prompt("show verify_token")[0] == "show"
    assert classify_zoom_prompt("how does retry work")[0] == "search"
    assert classify_zoom_prompt("where is HTTP_429")[0] == "where"
    assert classify_zoom_prompt("what changed recently")[0] == "changes"

    repo_root = tmp_path / "router_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "auth.py").write_text(
        "def verify_token(tok: str) -> bool:\n    return bool(tok)\n",
        encoding="utf-8",
    )
    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast", "--local"])[0] == 0

    routed_code, routed_out, _ = _cli(
        ["show verify_token", "--workspace", str(repo_root), "--local"]
    )
    assert routed_code == 0
    assert "verify_token" in routed_out

    typo_code, _, typo_err = _cli(["indxe"])
    assert typo_code == 2
    assert "Did you mean 'index'?" in typo_err
