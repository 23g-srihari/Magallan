"""Tests for magallan show CLI command, source lookup, lookalikes, and edge-case guards."""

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


def test_show_guards_missing_arg_file_path_unindexed_corrupt_and_unknown(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard empty query, file path mistake, unindexed/corrupt DBs, and unknown symbols."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "auth.py").write_text(
        "def verify_pin(pin: str) -> bool:\n    return len(pin) == 4\n",
        encoding="utf-8",
    )

    missing_code, _, missing_err = _cli(["show", "--workspace", str(repo_root)])
    assert missing_code == 2
    assert "Pass a symbol name or prompt" in missing_err

    assert _cli(["show", "verify_pin", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    unindexed_code, unindexed_out, _ = _cli(["show", "verify_pin", "--workspace", str(repo_root)])
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_out
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0

    file_code, _, file_err = _cli(["show", "src/auth.py", "--workspace", str(repo_root)])
    assert file_code == 2
    assert "magallan outline src/auth.py" in file_err

    unknown_code, _, unknown_err = _cli(["show", "nope_symbol_xyz", "--workspace", str(repo_root)])
    assert unknown_code == 2
    assert "No matching indexed symbol found" in unknown_err

    _, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    db_path.write_bytes(b"corrupt")
    assert _cli(["show", "verify_pin", "--workspace", str(repo_root)])[0] == 1


def test_show_exact_method_lookalikes_prompt_and_token_budget(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Render Class.method, duplicate symbol lookalikes, prompt matches, and --json budget."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "show_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "a.py").write_text(
        "class TokenGate:\n"
        "    def verify_pin(self, pin: str) -> bool:\n"
        "        return pin.isdigit()\n",
        encoding="utf-8",
    )
    (repo_root / "src" / "b.py").write_text(
        "def verify_pin(pin: str) -> bool:\n    return len(pin) == 6\n",
        encoding="utf-8",
    )

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast", "--local"])[0] == 0

    method_code, method_out, _ = _cli(
        ["show", "TokenGate.verify_pin", "--workspace", str(repo_root), "--local"]
    )
    assert method_code == 0
    assert "pin.isdigit()" in method_out

    dup_code, dup_out, _ = _cli(["show", "verify_pin", "--workspace", str(repo_root), "--local"])
    assert dup_code == 0
    assert "src/a.py" in dup_out or "src/b.py" in dup_out

    prompt_code, prompt_json, _ = _cli(
        [
            "show",
            "show verify_pin",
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
    assert "verify_pin" in payload["rendered_text"]
