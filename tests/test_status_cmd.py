"""Tests for magallan status health reporting, stop timestamps, --live polling, and guards."""

import io
import json
from pathlib import Path
from typing import Any

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.storage import (
    SqliteCheckpointStore,
    WorkspaceJobLock,
    resolve_workspace_storage_settings,
)
from magallan.app import (
    IndexingDependencies,
    RebuildCommandOptions,
    StatusCommandOptions,
    get_workspace_status,
)
from magallan.app.rebuild_command import execute_workspace_rebuild, plan_workspace_rebuild
from magallan.cli._status_cmd import _watch_live_status
from magallan.cli.app import run_cli
from magallan.clock import utc_now
from magallan.domain.indexing import (
    CheckpointStatus,
    IndexingMode,
    StatusCliState,
    fail_checkpoint,
    pause_checkpoint,
    start_checkpoint,
)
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


def test_status_unindexed_healthy_fast_smart_and_corrupt_guards(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Report unindexed, healthy Fast/Smart, backup status, and corrupt DB cleanly."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    for idx in range(3):
        (repo_root / "src" / f"m_{idx}.py").write_text(
            f"def fn_{idx}() -> int:\n    return {idx}\n", encoding="utf-8"
        )

    assert _cli(["status", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    unindexed_code, unindexed_out, _ = _cli(["status", "--workspace", str(repo_root)])
    assert unindexed_code == 2
    assert "Not indexed yet" in unindexed_out
    assert not data_home.exists()

    plan = plan_workspace_rebuild(
        RebuildCommandOptions(workspace_root=repo_root, deps_factory=lambda _r: _smart_deps())
    )
    execute_workspace_rebuild(
        plan,
        RebuildCommandOptions(
            workspace_root=repo_root, requested_mode="smart", deps_factory=lambda _r: _smart_deps()
        ),
    )
    assert _cli(["backup", "--workspace", str(repo_root)])[0] == 0

    smart_code, smart_out, _ = _cli(["status", "--workspace", str(repo_root)])
    assert smart_code == 0
    assert "Magallan Status" in smart_out
    assert "smart" in smart_out
    assert "100.0% embedded" in smart_out
    assert "verified .bak present" in smart_out
    assert "symbols" not in smart_out.lower()

    _cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    db_path.write_bytes(b"corrupt")
    corrupt_code, corrupt_json, _ = _cli(["status", "--workspace", str(repo_root), "--json"])
    assert corrupt_code == 1
    corrupt_payload = json.loads(corrupt_json)
    assert corrupt_payload["state"] == "corrupt-db"
    assert corrupt_payload["backup_valid"] is True
    assert "magallan restore" in corrupt_payload["message"]


def test_status_paused_failed_interrupted_and_live_polling(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Surface paused/failed stop timestamps, crashed jobs, active locks, and --live Ctrl+C."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "state_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "app.py").write_text("def run() -> int:\n    return 1\n", encoding="utf-8")
    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)

    with SqliteCheckpointStore(repo_root, cfg) as store:
        cp = start_checkpoint(IndexingMode.INSTANT, total_files=10, updated_at=utc_now())
        store.save_checkpoint(
            fail_checkpoint(cp, note="Low SSD space (< 500 MB free).", updated_at=utc_now())
        )

    failed_code, failed_out, _ = _cli(["status", "--workspace", str(repo_root)])
    assert failed_code == 1
    assert "Low SSD space" in failed_out
    assert "Stopped :" in failed_out
    assert "magallan resume" in failed_out

    with SqliteCheckpointStore(repo_root, cfg) as store:
        store.save_checkpoint(pause_checkpoint(cp, note="Paused by user.", updated_at=utc_now()))
    paused_outcome = get_workspace_status(StatusCommandOptions(workspace_root=repo_root))
    assert paused_outcome.state == StatusCliState.PAUSED
    assert paused_outcome.stopped_at

    with SqliteCheckpointStore(repo_root, cfg) as store:
        store.save_checkpoint(
            start_checkpoint(IndexingMode.INSTANT, total_files=10, updated_at=utc_now())
        )
    assert (
        get_workspace_status(StatusCommandOptions(workspace_root=repo_root)).state
        == StatusCliState.INTERRUPTED
    )

    with WorkspaceJobLock(db_path) as acquired:
        assert acquired is True
        running_code, running_json, _ = _cli(["status", "--workspace", str(repo_root), "--json"])
        assert running_code == 0
        assert json.loads(running_json)["state"] == "running"

        def _interrupt(_seconds: float) -> None:
            raise KeyboardInterrupt()

        live_out = io.StringIO()
        live_code = _watch_live_status(
            StatusCommandOptions(workspace_root=repo_root),
            as_json=False,
            out=live_out,
            sleep_fn=_interrupt,
        )
        assert live_code == 130
        assert "Stopped live status watch" in live_out.getvalue()

    with SqliteCheckpointStore(repo_root, cfg) as store:
        done_cp = start_checkpoint(
            IndexingMode.INSTANT, total_files=1, updated_at=utc_now()
        ).model_copy(update={"status": CheckpointStatus.COMPLETED, "processed_files": 1})
        store.save_checkpoint(done_cp)
    idle_live_code, idle_live_out, _ = _cli(["status", "--live", "--workspace", str(repo_root)])
    assert idle_live_code == 0
    assert "Magallan Status" in idle_live_out
