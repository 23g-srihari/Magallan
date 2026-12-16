"""Tests for magallan restore guards, in-place FTS5 repair, .bak recovery, and --from-backup."""

import io
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.storage import (
    WorkspaceJobLock,
    resolve_backup_path,
    resolve_workspace_storage_settings,
)
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.app import (
    IndexingDependencies,
    RebuildCommandOptions,
    RestoreCommandOptions,
    restore_workspace,
)
from magallan.app.rebuild_command import execute_workspace_rebuild, plan_workspace_rebuild
from magallan.cli.app import run_cli
from magallan.domain.indexing import RestoreCliStatus
from tests.test_multicore_and_gpu_burst import _ConfigurableEmbedBackend, _FakeCodeParser


def _cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    code = run_cli(argv, stdout=out, stderr=err, stdin=io.StringIO(""))
    return code, out.getvalue(), err.getvalue()


def _smart_deps(free_bytes: int = 50_000_000_000) -> IndexingDependencies:
    return IndexingDependencies(
        parser=_FakeCodeParser(),
        embedder_factory=lambda cfg, _p: FastEmbedAdapter(
            cfg, model_factory=lambda **_kw: _ConfigurableEmbedBackend()
        ),
        free_bytes_fn=lambda: free_bytes,
    )


class _FakeTtyInput(io.StringIO):
    def isatty(self) -> bool:
        return True


class _CtrlCTtyInput:
    def isatty(self) -> bool:
        return True

    def readline(self) -> str:
        raise KeyboardInterrupt()


def test_restore_guards_unindexed_healthy_lock_low_ssd_and_needs_rebuild(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard unindexed, healthy, locked, low-SSD, and unrecoverable DBs cleanly."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "main.py").write_text(
        "def hello() -> int:\n    return 1\n", encoding="utf-8"
    )

    assert _cli(["restore", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    unindexed_code, unindexed_out, _ = _cli(["restore", "--workspace", str(repo_root)])
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_out
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    healthy_code, healthy_out, _ = _cli(["restore", "--workspace", str(repo_root)])
    assert healthy_code == 0
    assert "already healthy" in healthy_out.lower()

    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    with WorkspaceJobLock(db_path) as acquired:
        assert acquired is True
        lock_code, lock_json, _ = _cli(["restore", "--workspace", str(repo_root), "--json"])
        assert lock_code == 2
        assert json.loads(lock_json)["status"] == "already-running"

    assert _cli(["backup", "--workspace", str(repo_root)])[0] == 0
    db_path.write_bytes(b"corrupt")
    low_ssd = restore_workspace(
        RestoreCommandOptions(workspace_root=repo_root, free_bytes_fn=lambda: 1024)
    )
    assert low_ssd.status == RestoreCliStatus.FAILED
    assert "Insufficient free SSD space" in low_ssd.message
    assert db_path.read_bytes() == b"corrupt"

    bak_path = resolve_backup_path(repo_root, settings=cfg)
    bak_path.write_bytes(b"bad-bak")
    rebuild_code, _, rebuild_err = _cli(["restore", "--workspace", str(repo_root)])
    assert rebuild_code == 1
    assert "magallan rebuild" in rebuild_err


def test_restore_in_place_fts_repair_preserves_smart_vectors(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Repair dropped FTS5 tables in place without wiping indexed files or Smart vectors."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "repair_repo"
    (repo_root / "src").mkdir(parents=True)
    for idx in range(3):
        (repo_root / "src" / f"mod_{idx}.py").write_text(
            f"def fn_{idx}() -> int:\n    return {idx}\n", encoding="utf-8"
        )

    plan = plan_workspace_rebuild(
        RebuildCommandOptions(workspace_root=repo_root, deps_factory=lambda _r: _smart_deps())
    )
    rebuilt = execute_workspace_rebuild(
        plan,
        RebuildCommandOptions(
            workspace_root=repo_root, requested_mode="smart", deps_factory=lambda _r: _smart_deps()
        ),
    )
    assert rebuilt.embedded_symbols > 0

    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute("DROP TABLE symbols_fts")
        conn.commit()
    assert inspect_db_readonly(db_path, cfg).is_healthy is False

    code, out, _ = _cli(["restore", "--workspace", str(repo_root)])
    assert code == 0
    assert "Magallan Restore" in out
    assert "symbols" not in out.lower()
    health = inspect_db_readonly(db_path, cfg)
    assert health.is_healthy is True
    assert health.embedded_symbols == rebuilt.embedded_symbols


def test_restore_from_backup_for_corrupt_missing_and_healthy_confirmation(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Restore from .bak on missing/corrupt DB and enforce --from-backup confirmation."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "bak_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "app.py").write_text("def run() -> int:\n    return 1\n", encoding="utf-8")

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast", "--local"])[0] == 0
    assert _cli(["backup", "--workspace", str(repo_root), "--local"])[0] == 0
    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=True)

    non_tty_code, _, non_tty_err = _cli(
        ["restore", "--from-backup", "--workspace", str(repo_root), "--local"]
    )
    assert non_tty_code == 2
    assert "Pass --yes" in non_tty_err

    out_c, err_c = io.StringIO(), io.StringIO()
    assert (
        run_cli(
            ["restore", "--from-backup", "--workspace", str(repo_root), "--local"],
            stdout=out_c,
            stderr=err_c,
            stdin=_CtrlCTtyInput(),  # type: ignore[arg-type]
        )
        == 130
    )

    out_n, err_n = io.StringIO(), io.StringIO()
    assert (
        run_cli(
            ["restore", "--from-backup", "--workspace", str(repo_root), "--local"],
            stdout=out_n,
            stderr=err_n,
            stdin=_FakeTtyInput("n\n"),
        )
        == 0
    )
    assert "Cancelled" in out_n.getvalue()

    db_path.unlink()
    restored_code, restored_out, _ = _cli(["restore", "--workspace", str(repo_root), "--local"])
    assert restored_code == 0
    assert "magallan sync" in restored_out
    assert inspect_db_readonly(db_path, cfg).is_healthy is True

    explicit_code, explicit_json, _ = _cli(
        ["restore", "--from-backup", "--yes", "--workspace", str(repo_root), "--local", "--json"]
    )
    assert explicit_code == 0
    assert json.loads(explicit_json)["status"] == "restored-backup"
