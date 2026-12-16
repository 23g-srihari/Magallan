"""Tests for magallan impact CLI command, graph directions, prompts, and edge-case guards."""

import io
import json
from pathlib import Path
from typing import Any

from magallan.adapters.storage import resolve_workspace_storage_settings
from magallan.cli.app import run_cli


def _cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    code = run_cli(argv, stdout=out, stderr=err, stdin=io.StringIO(""))
    return code, out.getvalue(), err.getvalue()


def test_impact_guards_missing_arg_bad_direction_unindexed_and_unknown_symbol(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard empty query, bad --direction, unindexed/corrupt DBs, and unknown symbols."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "core.py").write_text(
        "def validate_token(tok: str) -> bool:\n    return bool(tok)\n",
        encoding="utf-8",
    )

    missing_code, _, missing_err = _cli(["impact", "--workspace", str(repo_root)])
    assert missing_code == 2
    assert "Pass a symbol name or prompt" in missing_err

    assert _cli(["impact", "validate_token", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    unindexed_code, unindexed_out, _ = _cli(
        ["impact", "validate_token", "--workspace", str(repo_root)]
    )
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_out
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    bad_dir_code, _, bad_dir_err = _cli(
        ["impact", "validate_token", "--direction", "sideways", "--workspace", str(repo_root)]
    )
    assert bad_dir_code == 1
    assert "Invalid --direction" in bad_dir_err

    unknown_code, _, unknown_err = _cli(
        ["impact", "nonexistent_symbol_xyz", "--workspace", str(repo_root)]
    )
    assert unknown_code == 2
    assert "No matching indexed symbol found" in unknown_err

    _, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    db_path.write_bytes(b"corrupt")
    assert _cli(["impact", "validate_token", "--workspace", str(repo_root)])[0] == 1


def test_impact_callers_deps_tests_isolated_symbol_and_prompt_json(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Trace callers, deps, covering tests, isolated symbols, and prompts inside token budget."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "graph_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "tests").mkdir(parents=True)
    (repo_root / "src" / "core.py").write_text(
        "def validate_token(tok: str) -> bool:\n    return bool(tok)\n\n"
        "def isolated_helper() -> int:\n    return 42\n",
        encoding="utf-8",
    )
    (repo_root / "src" / "handler.py").write_text(
        "from src.core import validate_token\n\n"
        "def handle_login(tok: str) -> bool:\n    return validate_token(tok)\n",
        encoding="utf-8",
    )
    (repo_root / "tests" / "test_core.py").write_text(
        "from src.core import validate_token\n\n"
        "def test_validate_token() -> None:\n    assert validate_token('ok') is True\n",
        encoding="utf-8",
    )

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast", "--local"])[0] == 0

    both_code, both_out, _ = _cli(
        ["impact", "validate_token", "--workspace", str(repo_root), "--local"]
    )
    assert both_code == 0
    assert "handle_login" in both_out or "handler.py" in both_out

    isolated_code, _, _ = _cli(
        ["impact", "isolated_helper", "--workspace", str(repo_root), "--local"]
    )
    assert isolated_code == 0

    prompt_code, prompt_json, _ = _cli(
        [
            "impact",
            "who calls validate_token",
            "--direction",
            "impact",
            "--workspace",
            str(repo_root),
            "--local",
            "--max-tokens",
            "600",
            "--json",
        ]
    )
    assert prompt_code == 0
    payload = json.loads(prompt_json)
    assert payload["status"] == "ok"
    assert payload["token_count"] <= 600
    assert "validate_token" in payload["rendered_text"]
