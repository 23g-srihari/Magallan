"""End-to-end and edge-case tests for magallan prune."""

import io
import json
import shutil
from pathlib import Path
from typing import Any

from magallan.adapters.storage import (
    list_stored_workspaces,
    resolve_workspace_storage_settings,
)
from magallan.app import IndexingDependencies, IndexingService
from magallan.cli import run_cli
from magallan.domain.indexing import IndexingMode
from tests.test_multicore_and_gpu_burst import _FakeCodeParser


class _FakeTtyInput(io.StringIO):
    def isatty(self) -> bool:
        return True


def _seed_repo(root: Path, data_home: Path) -> Path:
    (root / "src").mkdir(parents=True)
    (root / "src" / "mod.py").write_text("def mod() -> int:\n    return 1\n", encoding="utf-8")
    cfg, _, db_path = resolve_workspace_storage_settings(root, data_dir_override=data_home)
    deps = IndexingDependencies(parser=_FakeCodeParser(), free_bytes_fn=lambda: 50_000_000_000)
    with IndexingService(root, settings=cfg, deps=deps) as svc:
        svc.index(IndexingMode.INSTANT)
    return db_path


def test_prune_empty_and_no_stale_repos(tmp_path: Path, monkeypatch: Any) -> None:
    """Exit cleanly without touching files when AppData is empty or all repos exist."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))

    out, err = io.StringIO(), io.StringIO()
    assert run_cli(["prune"], stdout=out, stderr=err) == 0
    assert "No stale workspaces to prune." in out.getvalue()
    assert not data_home.exists()

    json_out = io.StringIO()
    assert run_cli(["prune", "--json"], stdout=json_out, stderr=io.StringIO()) == 0
    assert json.loads(json_out.getvalue())["freed_bytes"] == 0

    live_repo = tmp_path / "active_repo"
    _seed_repo(live_repo, data_home)
    out2 = io.StringIO()
    assert run_cli(["prune", "--yes"], stdout=out2, stderr=io.StringIO()) == 0
    assert "No stale workspaces to prune." in out2.getvalue()


def test_prune_dry_run_prompts_safety_and_preserves_active_and_local_corrupt(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Protect active and existing-repo corrupt DBs while pruning only stale entries."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))

    active_repo = tmp_path / "active_ok"
    active_corrupt = tmp_path / "active_corrupt"
    deleted_repo = tmp_path / "deleted_stale"
    _seed_repo(active_repo, data_home)
    corrupt_db = _seed_repo(active_corrupt, data_home)
    corrupt_db.write_bytes(b"corrupt-bytes")
    deleted_db = _seed_repo(deleted_repo, data_home)
    shutil.rmtree(deleted_repo)

    orphan_dir = data_home / "indexes" / "orphan-001122334455"
    orphan_dir.mkdir(parents=True)
    (orphan_dir / "index.db").write_bytes(b"orphan-corrupt")

    dry_out = io.StringIO()
    assert run_cli(["prune", "--dry-run"], stdout=dry_out, stderr=io.StringIO()) == 0
    assert "Dry run" in dry_out.getvalue()
    assert deleted_db.parent.name in dry_out.getvalue()
    assert orphan_dir.name in dry_out.getvalue()
    assert deleted_db.exists()
    assert orphan_dir.exists()

    non_tty_err = io.StringIO()
    assert run_cli(["prune"], stdout=io.StringIO(), stderr=non_tty_err, stdin=io.StringIO("")) == 2
    assert "Pass --yes" in non_tty_err.getvalue()
    assert deleted_db.exists()

    cancel_out = io.StringIO()
    assert (
        run_cli(["prune"], stdout=cancel_out, stderr=io.StringIO(), stdin=_FakeTtyInput("n\n")) == 0
    )
    assert "Cancelled." in cancel_out.getvalue()
    assert deleted_db.exists()

    yes_out = io.StringIO()
    assert run_cli(["prune"], stdout=yes_out, stderr=io.StringIO(), stdin=_FakeTtyInput("y\n")) == 0
    assert "Removed 2 stale workspace(s)" in yes_out.getvalue()
    assert not deleted_db.parent.exists()
    assert not orphan_dir.exists()
    assert corrupt_db.exists()
    assert len(list_stored_workspaces(data_dir_override=data_home)) == 2


def test_prune_yes_json_and_locked_file_isolation(tmp_path: Path, monkeypatch: Any) -> None:
    """Return JSON output and isolate locked folders without aborting unlocked removals."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))

    gone_a = tmp_path / "gone_a"
    gone_b = tmp_path / "gone_b"
    db_a = _seed_repo(gone_a, data_home)
    db_b = _seed_repo(gone_b, data_home)
    shutil.rmtree(gone_a)
    shutil.rmtree(gone_b)

    real_rmtree = shutil.rmtree

    def _fail_on_a(target: Path, *args: Any, **kwargs: Any) -> None:
        if Path(target).name == db_a.parent.name:
            raise PermissionError("WinError 32 file in use")
        real_rmtree(target, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", _fail_on_a)
    out, err = io.StringIO(), io.StringIO()
    exit_code = run_cli(["prune", "--yes"], stdout=out, stderr=err)
    assert exit_code == 1
    assert "Removed 1 stale workspace(s)" in out.getvalue()
    assert db_a.parent.name in err.getvalue()
    assert db_a.parent.exists()
    assert not db_b.parent.exists()

    monkeypatch.setattr(shutil, "rmtree", real_rmtree)
    json_out = io.StringIO()
    assert run_cli(["prune", "--yes", "--json"], stdout=json_out, stderr=io.StringIO()) == 0
    payload = json.loads(json_out.getvalue())
    assert len(payload["removed"]) == 1
    assert not db_a.parent.exists()
