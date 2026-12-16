"""Tests for magallan overview CLI command, query focus, token budgets, and guards."""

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


def test_overview_guards_empty_repo_and_budgeted_output(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard missing/unindexed/corrupt repos, empty repos, query focus, and --max-tokens."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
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

    assert _cli(["overview", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    unindexed_code, unindexed_out, _ = _cli(["overview", "--workspace", str(repo_root)])
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_out
    assert not data_home.exists()

    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    temp_file = empty_repo / "temp.py"
    temp_file.write_text("x = 1\n", encoding="utf-8")
    assert _cli(["index", "--workspace", str(empty_repo), "--mode", "fast"])[0] == 0
    temp_file.unlink()
    assert _cli(["sync", "--workspace", str(empty_repo)])[0] == 0
    empty_code, empty_out, _ = _cli(["overview", "--workspace", str(empty_repo)])
    assert empty_code == 0
    assert "No indexed files found" in empty_out

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    ok_code, ok_out, _ = _cli(["overview", "--workspace", str(repo_root)])
    assert ok_code == 0
    assert "auth" in ok_out or "billing" in ok_out

    focused_code, focused_json, _ = _cli(
        [
            "overview",
            "auth",
            "--workspace",
            str(repo_root),
            "--max-tokens",
            "500",
            "--json",
        ]
    )
    assert focused_code == 0
    payload = json.loads(focused_json)
    assert payload["status"] == "ok"
    assert payload["token_count"] <= 500
    assert "auth" in payload["rendered_text"]

    _, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    db_path.write_bytes(b"corrupt")
    corrupt_code, _, corrupt_err = _cli(["overview", "--workspace", str(repo_root)])
    assert corrupt_code == 1
    assert "damaged" in corrupt_err.lower()
