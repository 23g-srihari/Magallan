"""Tests for magallan backup guards, atomic .bak replacement, and Smart vector integrity."""

import io
import json
from pathlib import Path
from typing import Any

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.storage import (
    WorkspaceJobLock,
    resolve_backup_path,
    resolve_workspace_storage_settings,
    restore_db_from_backup,
)
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.app import (
    BackupCommandOptions,
    IndexingDependencies,
    RebuildCommandOptions,
    backup_workspace,
)
from magallan.app.rebuild_command import execute_workspace_rebuild, plan_workspace_rebuild
from magallan.cli.app import run_cli
from magallan.domain.indexing import BackupCliStatus
from tests.test_multicore_and_gpu_burst import _ConfigurableEmbedBackend, _FakeCodeParser


def _smart_deps(free_bytes: int = 50_000_000_000) -> IndexingDependencies:
    return IndexingDependencies(
        parser=_FakeCodeParser(),
        embedder_factory=lambda cfg, _p: FastEmbedAdapter(
            cfg, model_factory=lambda **_kw: _ConfigurableEmbedBackend()
        ),
        free_bytes_fn=lambda: free_bytes,
    )


def _cli(argv: list[str], stdin_text: str = "") -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    code = run_cli(argv, stdout=out, stderr=err, stdin=io.StringIO(stdin_text))
    return code, out.getvalue(), err.getvalue()


class _FakeTtyInput(io.StringIO):
    def isatty(self) -> bool:
        return True


class _CtrlCTtyInput:
    def isatty(self) -> bool:
        return True

    def readline(self) -> str:
        raise KeyboardInterrupt()


def test_backup_guards_unindexed_invalid_lock_low_ssd_and_corrupt_preserves_old_bak(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard missing/unindexed repos, locks, low SSD, and corrupt DB without harming old .bak."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "main.py").write_text(
        "def hello() -> int:\n    return 1\n", encoding="utf-8"
    )

    assert _cli(["backup", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    unindexed_code, unindexed_out, _ = _cli(["backup", "--workspace", str(repo_root)])
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_out
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)

    with WorkspaceJobLock(db_path) as acquired:
        assert acquired is True
        lock_code, lock_json, _ = _cli(["backup", "--workspace", str(repo_root), "--json"])
        assert lock_code == 2
        assert json.loads(lock_json)["status"] == "already-running"

    first_code, first_out, _ = _cli(["backup", "--workspace", str(repo_root)])
    assert first_code == 0
    assert "Magallan Backup" in first_out
    assert "Created verified .bak" in first_out
    assert "symbols" not in first_out.lower()
    bak_path = resolve_backup_path(repo_root, settings=cfg)
    assert bak_path.is_file()
    original_bak_bytes = bak_path.read_bytes()

    low_ssd = backup_workspace(
        BackupCommandOptions(workspace_root=repo_root, free_bytes_fn=lambda: 1024)
    )
    assert low_ssd.status == BackupCliStatus.FAILED
    assert "Insufficient free SSD space" in low_ssd.message
    assert bak_path.read_bytes() == original_bak_bytes

    db_path.write_bytes(b"corrupt")
    corrupt_code, corrupt_out, corrupt_err = _cli(["backup", "--workspace", str(repo_root)])
    assert corrupt_code == 1
    assert corrupt_out == ""
    assert "damaged" in corrupt_err.lower()
    assert bak_path.read_bytes() == original_bak_bytes


def test_backup_replaces_existing_local_snapshot_and_preserves_smart_vectors(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Replace existing .bak cleanly, support --local, and keep Smart AI vectors restorable."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "smart_repo"
    (repo_root / "src").mkdir(parents=True)
    for idx in range(3):
        (repo_root / "src" / f"mod_{idx}.py").write_text(
            f"def fn_{idx}() -> int:\n    return {idx}\n", encoding="utf-8"
        )

    plan = plan_workspace_rebuild(
        RebuildCommandOptions(
            workspace_root=repo_root,
            use_local=True,
            deps_factory=lambda _r: _smart_deps(),
        )
    )
    rebuilt = execute_workspace_rebuild(
        plan,
        RebuildCommandOptions(
            workspace_root=repo_root,
            use_local=True,
            requested_mode="smart",
            deps_factory=lambda _r: _smart_deps(),
        ),
    )
    assert rebuilt.embedded_symbols > 0

    first_code, first_json, _ = _cli(["backup", "--workspace", str(repo_root), "--local", "--json"])
    assert first_code == 0
    first_payload = json.loads(first_json)
    assert first_payload["status"] == "backed-up"
    assert first_payload["replaced_existing"] is False
    assert first_payload["backup_bytes"] > 0

    second_code, second_json, _ = _cli(
        ["backup", "--workspace", str(repo_root), "--local", "--json"]
    )
    assert second_code == 0
    second_payload = json.loads(second_json)
    assert second_payload["status"] == "backed-up"
    assert second_payload["replaced_existing"] is True

    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=True)
    db_path.write_bytes(b"corrupt")
    assert restore_db_from_backup(repo_root, settings=cfg) is True
    health = inspect_db_readonly(db_path, cfg)
    assert health.is_healthy is True
    assert health.embedded_symbols == rebuilt.embedded_symbols


def test_backup_delete_guards_confirmation_ctrl_c_and_preserves_index_db(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Delete .bak safely with confirmation, Ctrl+C handling, and zero harm to index.db."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "del_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "main.py").write_text(
        "def hello() -> int:\n    return 1\n", encoding="utf-8"
    )

    no_bak_code, no_bak_out, _ = _cli(["backup", "--delete", "--workspace", str(repo_root)])
    assert no_bak_code == 0
    assert "No backup snapshot found" in no_bak_out
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    assert _cli(["backup", "--workspace", str(repo_root)])[0] == 0
    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    bak_path = resolve_backup_path(repo_root, settings=cfg)
    tmp_bak = bak_path.with_name(f"{bak_path.name}.tmp")
    tmp_bak.write_bytes(b"stale-tmp")
    assert bak_path.is_file()

    non_tty_code, _, non_tty_err = _cli(["backup", "--delete", "--workspace", str(repo_root)])
    assert non_tty_code == 2
    assert "Pass --yes" in non_tty_err
    assert bak_path.is_file()

    out_buf, err_buf = io.StringIO(), io.StringIO()
    ctrl_c_code = run_cli(
        ["backup", "--delete", "--workspace", str(repo_root)],
        stdout=out_buf,
        stderr=err_buf,
        stdin=_CtrlCTtyInput(),  # type: ignore[arg-type]
    )
    assert ctrl_c_code == 130
    assert "Cancelled" in out_buf.getvalue()
    assert bak_path.is_file()

    out_no, err_no = io.StringIO(), io.StringIO()
    declined_code = run_cli(
        ["backup", "--delete", "--workspace", str(repo_root)],
        stdout=out_no,
        stderr=err_no,
        stdin=_FakeTtyInput("n\n"),
    )
    assert declined_code == 0
    assert "Cancelled" in out_no.getvalue()
    assert bak_path.is_file()

    with WorkspaceJobLock(db_path) as acquired:
        assert acquired is True
        lock_code, lock_json, _ = _cli(
            ["backup", "--delete", "--yes", "--workspace", str(repo_root), "--json"]
        )
        assert lock_code == 2
        assert json.loads(lock_json)["status"] == "already-running"
        assert bak_path.is_file()


def test_backup_delete_executes_and_keeps_index_db_intact(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Delete .bak and .bak.tmp on confirmation or --yes while leaving index.db intact."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "del_exec_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "main.py").write_text(
        "def hello() -> int:\n    return 1\n", encoding="utf-8"
    )
    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    assert _cli(["backup", "--workspace", str(repo_root)])[0] == 0

    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    bak_path = resolve_backup_path(repo_root, settings=cfg)
    tmp_bak = bak_path.with_name(f"{bak_path.name}.tmp")
    tmp_bak.write_bytes(b"stale-tmp")

    db_path_bytes = db_path.read_bytes()
    out_yes, err_yes = io.StringIO(), io.StringIO()
    yes_code = run_cli(
        ["backup", "--delete", "--workspace", str(repo_root)],
        stdout=out_yes,
        stderr=err_yes,
        stdin=_FakeTtyInput("y\n"),
    )
    assert yes_code == 0
    assert "Deleted .bak" in out_yes.getvalue()
    assert not bak_path.exists()
    assert not tmp_bak.exists()
    assert db_path.read_bytes() == db_path_bytes

    assert _cli(["backup", "--workspace", str(repo_root)])[0] == 0
    db_path.write_bytes(b"corrupt")
    json_code, json_out, _ = _cli(
        ["backup", "--delete", "--yes", "--workspace", str(repo_root), "--json"]
    )
    assert json_code == 0
    assert json.loads(json_out)["status"] == "deleted"
    assert not bak_path.exists()
