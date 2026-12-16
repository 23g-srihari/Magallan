"""Tests for magallan outline CLI command, file/prompt resolution, and edge-case guards."""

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


def test_outline_guards_missing_arg_folder_traversal_unindexed_and_unknown(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard empty arg, folder target, path traversal, unindexed repos, and unknown files."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
    (repo_root / "src" / "auth").mkdir(parents=True)
    (repo_root / "src" / "auth" / "login.py").write_text(
        "def authenticate_user(name: str) -> bool:\n    return bool(name)\n",
        encoding="utf-8",
    )

    missing_code, _, missing_err = _cli(["outline", "--workspace", str(repo_root)])
    assert missing_code == 2
    assert "Pass a file path or prompt" in missing_err

    assert _cli(["outline", "login.py", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    unindexed_code, unindexed_out, _ = _cli(["outline", "login.py", "--workspace", str(repo_root)])
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_out
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    assert _cli(["outline", "../outside.py", "--workspace", str(repo_root)])[0] == 2

    folder_code, _, folder_err = _cli(["outline", "src/auth", "--workspace", str(repo_root)])
    assert folder_code == 2
    assert "magallan service src/auth" in folder_err

    unknown_code, _, unknown_err = _cli(["outline", "nope_xyz.py", "--workspace", str(repo_root)])
    assert unknown_code == 2
    assert "No matching indexed file found" in unknown_err

    _, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    db_path.write_bytes(b"corrupt")
    assert _cli(["outline", "login.py", "--workspace", str(repo_root)])[0] == 1


def test_outline_exact_windows_path_short_name_prompt_and_token_budget(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Resolve exact Windows paths, short filenames, prompts, and enforce --max-tokens."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "out_repo"
    (repo_root / "src" / "auth").mkdir(parents=True)
    (repo_root / "src" / "auth" / "login.py").write_text(
        "class AuthService:\n"
        "    def authenticate_user(self, name: str) -> bool:\n"
        "        secret_body_line = name.strip()\n"
        "        return bool(secret_body_line)\n",
        encoding="utf-8",
    )

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast", "--local"])[0] == 0

    exact_code, exact_out, _ = _cli(
        ["outline", r".\src\auth\login.py", "--workspace", str(repo_root), "--local"]
    )
    assert exact_code == 0
    assert "AuthService" in exact_out
    assert "secret_body_line" not in exact_out

    short_code, short_out, _ = _cli(
        ["outline", "login.py", "--workspace", str(repo_root), "--local"]
    )
    assert short_code == 0
    assert "authenticate_user" in short_out

    prompt_code, prompt_json, _ = _cli(
        [
            "outline",
            "authenticate_user",
            "--workspace",
            str(repo_root),
            "--local",
            "--max-tokens",
            "500",
            "--json",
        ]
    )
    assert prompt_code == 0
    payload = json.loads(prompt_json)
    assert payload["status"] == "ok"
    assert payload["token_count"] <= 500
    assert "AuthService" in payload["rendered_text"]
