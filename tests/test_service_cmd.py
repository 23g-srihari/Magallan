"""Tests for magallan service CLI command, folder/prompt resolution, and edge-case guards."""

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


def test_service_guards_missing_arg_traversal_unindexed_and_unknown_folder(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard empty query, path traversal, unindexed repos, and unknown folder names cleanly."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
    (repo_root / "src" / "auth").mkdir(parents=True)
    (repo_root / "src" / "auth" / "login.py").write_text(
        "def authenticate_user(name: str) -> bool:\n    return bool(name)\n",
        encoding="utf-8",
    )

    missing_arg_code, _, missing_arg_err = _cli(["service", "--workspace", str(repo_root)])
    assert missing_arg_code == 2
    assert "Pass a folder path or prompt" in missing_arg_err

    assert _cli(["service", "auth", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    unindexed_code, unindexed_out, _ = _cli(["service", "auth", "--workspace", str(repo_root)])
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_out
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    assert _cli(["service", "../outside", "--workspace", str(repo_root)])[0] == 2
    unknown_code, _, unknown_err = _cli(
        ["service", "does_not_exist", "--workspace", str(repo_root)]
    )
    assert unknown_code == 2
    assert "No matching indexed folder found" in unknown_err

    _, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    db_path.write_bytes(b"corrupt")
    corrupt_code, _, corrupt_err = _cli(["service", "auth", "--workspace", str(repo_root)])
    assert corrupt_code == 1
    assert "damaged" in corrupt_err.lower()


def test_service_exact_path_windows_slashes_file_parent_and_prompt_json(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Resolve exact folders, Windows slashes, file-to-parent folders, and prompts inside budget."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "svc_repo"
    (repo_root / "src" / "auth").mkdir(parents=True)
    (repo_root / "src" / "auth" / "login.py").write_text(
        "def authenticate_user(name: str) -> bool:\n    return bool(name)\n",
        encoding="utf-8",
    )
    (repo_root / "src" / "billing").mkdir(parents=True)
    (repo_root / "src" / "billing" / "invoice.py").write_text(
        "def create_invoice(amount: int) -> int:\n    return amount\n",
        encoding="utf-8",
    )

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast", "--local"])[0] == 0

    exact_code, exact_out, _ = _cli(
        ["service", r".\src\auth\\", "--workspace", str(repo_root), "--local"]
    )
    assert exact_code == 0
    assert "login.py" in exact_out

    file_code, file_out, _ = _cli(
        ["service", "src/auth/login.py", "--workspace", str(repo_root), "--local"]
    )
    assert file_code == 0
    assert "login.py" in file_out

    prompt_code, prompt_json, _ = _cli(
        [
            "service",
            "billing",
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
    assert "invoice.py" in payload["rendered_text"]
