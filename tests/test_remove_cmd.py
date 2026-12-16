"""Tests for magallan remove single-repo, --all, --keep-backup, and safety guards."""

import io
import json
from pathlib import Path
from typing import Any

from magallan.adapters.storage import (
    WorkspaceJobLock,
    resolve_backup_path,
    resolve_workspace_storage_settings,
)
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.cli.app import run_cli


def _cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    code = run_cli(argv, stdout=out, stderr=err, stdin=io.StringIO(""))
    return code, out.getvalue(), err.getvalue()


class _FakeTtyInput(io.StringIO):
    def isatty(self) -> bool:
        return True


class _CtrlCTtyInput:
    def isatty(self) -> bool:
        return True

    def readline(self) -> str:
        raise KeyboardInterrupt()


def test_remove_guards_confirmation_ctrl_c_and_lock(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard unindexed repos, flag conflicts, confirmation, Ctrl+C, and active locks."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "main.py").write_text(
        "def hello() -> int:\n    return 1\n", encoding="utf-8"
    )

    assert _cli(["remove", "--all", "--workspace", str(repo_root)])[0] == 2
    assert _cli(["remove", "--all", "--local"])[0] == 2
    assert _cli(["remove", "--workspace", str(tmp_path / "missing_repo")])[0] == 2

    unindexed_code, unindexed_out, _ = _cli(["remove", "--workspace", str(repo_root)])
    assert unindexed_code == 0
    assert "not indexed yet" in unindexed_out
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    _cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)

    non_tty_code, _, non_tty_err = _cli(["remove", "--workspace", str(repo_root)])
    assert non_tty_code == 2
    assert "Pass --yes" in non_tty_err
    assert db_path.is_file()

    out_c, err_c = io.StringIO(), io.StringIO()
    assert (
        run_cli(
            ["remove", "--workspace", str(repo_root)],
            stdout=out_c,
            stderr=err_c,
            stdin=_CtrlCTtyInput(),  # type: ignore[arg-type]
        )
        == 130
    )
    assert db_path.is_file()

    out_n, err_n = io.StringIO(), io.StringIO()
    assert (
        run_cli(
            ["remove", "--workspace", str(repo_root)],
            stdout=out_n,
            stderr=err_n,
            stdin=_FakeTtyInput("n\n"),
        )
        == 0
    )
    assert "Cancelled" in out_n.getvalue()
    assert db_path.is_file()

    with WorkspaceJobLock(db_path) as acquired:
        assert acquired is True
        lock_code, lock_json, _ = _cli(["remove", "--yes", "--workspace", str(repo_root), "--json"])
        assert lock_code == 2
        assert json.loads(lock_json)["status"] == "already-running"
        assert db_path.is_file()


def test_remove_single_repo_local_keep_backup_and_all(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Delete single-repo, --local, --keep-backup (restorable), and --all indexes cleanly."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    for repo in (repo_a, repo_b):
        (repo / "src").mkdir(parents=True)
        (repo / "src" / "app.py").write_text("def run() -> int:\n    return 1\n", encoding="utf-8")

    assert _cli(["index", "--workspace", str(repo_a), "--mode", "fast"])[0] == 0
    assert _cli(["backup", "--workspace", str(repo_a)])[0] == 0
    cfg_a, _, db_a = resolve_workspace_storage_settings(repo_a, use_local=False)
    bak_a = resolve_backup_path(repo_a, settings=cfg_a)

    keep_code, keep_out, _ = _cli(["remove", "--keep-backup", "--yes", "--workspace", str(repo_a)])
    assert keep_code == 0
    assert "symbols" not in keep_out.lower()
    assert not db_a.exists()
    assert bak_a.is_file()
    assert _cli(["restore", "--workspace", str(repo_a)])[0] == 0
    assert inspect_db_readonly(db_a, cfg_a).is_healthy is True

    assert _cli(["index", "--workspace", str(repo_b), "--mode", "fast"])[0] == 0
    assert _cli(["index", "--workspace", str(repo_a), "--mode", "fast", "--local"])[0] == 0
    _, _, local_db = resolve_workspace_storage_settings(repo_a, use_local=True)
    assert local_db.is_file()

    assert _cli(["remove", "--local", "--yes", "--workspace", str(repo_a)])[0] == 0
    assert not local_db.exists()
    assert not (repo_a / ".magallan").exists()

    all_code, all_json, _ = _cli(["remove", "--all", "--yes", "--json"])
    assert all_code == 0
    payload = json.loads(all_json)
    assert payload["status"] == "removed"
    assert payload["removed_count"] == 2
    assert payload["freed_bytes"] > 0
    assert not db_a.parent.exists()

    empty_all_code, empty_all_out, _ = _cli(["remove", "--all"])
    assert empty_all_code == 0
    assert "No indexed workspaces found" in empty_all_out
