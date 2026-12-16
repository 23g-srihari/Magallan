"""Tests for magallan watch catch-up, folder/.gitignore sync, SSD stop, and IDE alerts."""

import io
import json
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.storage import SqliteIndexStore, resolve_workspace_storage_settings
from magallan.app import (
    IndexingDependencies,
    McpWorkspaceRuntime,
    WatchCommandOptions,
    watch_workspace,
)
from magallan.cli import run_cli
from magallan.domain.indexing import WatchBatchEvent, WatchCliStatus
from tests.test_multicore_and_gpu_burst import _ConfigurableEmbedBackend, _FakeCodeParser


def _seed_repo(repo_root: Path) -> None:
    (repo_root / "src" / "old_pkg").mkdir(parents=True)
    (repo_root / "src" / "alpha.py").write_text(
        "def alpha() -> int:\n    return 1\n", encoding="utf-8"
    )
    (repo_root / "src" / "old_pkg" / "gone.py").write_text(
        "def gone_fn() -> int:\n    return 2\n", encoding="utf-8"
    )
    (repo_root / "src" / "drop_me.py").write_text(
        "def drop_me() -> int:\n    return 3\n", encoding="utf-8"
    )


def _deps_with_free_fn(free_fn: Any) -> IndexingDependencies:
    return IndexingDependencies(
        parser=_FakeCodeParser(),
        embedder_factory=lambda cfg, _p: FastEmbedAdapter(
            cfg, model_factory=lambda **_kw: _ConfigurableEmbedBackend()
        ),
        free_bytes_fn=free_fn,
    )


def test_watch_requires_index_first_and_locks_fast_vs_smart_mode(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Reject unindexed repos cleanly and enforce Fast/Smart mode lock."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "unindexed"
    _seed_repo(repo_root)

    out_buf = io.StringIO()
    assert (
        run_cli(["watch", "--workspace", str(repo_root)], stdout=out_buf, stderr=io.StringIO()) == 2
    )
    assert "Run 'magallan index' first" in out_buf.getvalue()
    assert not data_home.exists()

    assert (
        run_cli(
            ["index", "--workspace", str(repo_root), "--mode", "fast"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 0
    )
    lock_out = io.StringIO()
    assert (
        run_cli(
            ["watch", "--workspace", str(repo_root), "--mode", "smart", "--json"],
            stdout=lock_out,
            stderr=io.StringIO(),
        )
        == 2
    )
    assert json.loads(lock_out.getvalue())["status"] == "mode-locked"


def test_watch_startup_catchup_live_edits_gitignore_folder_delete_and_temp_skip(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Catch pre-watch edits, live saves, folder deletes, and .gitignore edits cleanly."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "live_repo"
    _seed_repo(repo_root)
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root), "--mode", "fast"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 0
    )

    (repo_root / "src" / "pre_edit.py").write_text(
        "def pre_fn() -> int:\n    return 9\n", encoding="utf-8"
    )
    events: list[WatchBatchEvent] = []
    stop_flag = threading.Event()
    watching_started = threading.Event()
    added_synced = threading.Event()
    cleanup_synced = threading.Event()

    def _on_ev(ev: WatchBatchEvent) -> None:
        events.append(ev)
        if ev.status == WatchCliStatus.UP_TO_DATE:
            watching_started.set()
        if ev.status == WatchCliStatus.SYNCED:
            if (repo_root / "src" / "added.py").exists() and ev.parsed_files >= 1:
                added_synced.set()
            if not (repo_root / "src" / "old_pkg").exists() and ev.deleted_files >= 2:
                cleanup_synced.set()

    outcome_box: list[Any] = []
    opts = WatchCommandOptions(
        workspace_root=repo_root,
        debounce_ms=25,
        poll_interval_ms=20,
        prefer_watchfiles=False,
        stop_requested=stop_flag.is_set,
        on_event=_on_ev,
    )
    worker = threading.Thread(target=lambda: outcome_box.append(watch_workspace(opts)), daemon=True)
    worker.start()
    try:
        assert watching_started.wait(timeout=4.0)
        time.sleep(0.06)
        (repo_root / "src" / ".alpha.py.swp").write_text("temp swap", encoding="utf-8")
        (repo_root / "src" / "added.py").write_text(
            "def added() -> int:\n    return 4\n", encoding="utf-8"
        )
        assert added_synced.wait(timeout=4.0)
        shutil.rmtree(repo_root / "src" / "old_pkg")
        (repo_root / ".gitignore").write_text("src/drop_me.py\n", encoding="utf-8")
        assert cleanup_synced.wait(timeout=4.0)
    finally:
        stop_flag.set()
        worker.join(timeout=3.0)

    outcome = outcome_box[0]
    assert outcome.status == WatchCliStatus.STOPPED
    assert outcome.batches_synced >= 2
    assert any(ev.added_files >= 1 for ev in events)
    assert any(ev.deleted_files >= 2 for ev in events)

    cfg, _, _ = resolve_workspace_storage_settings(repo_root, use_local=False)
    store = SqliteIndexStore(repo_root, settings=cfg)
    try:
        tracked = set(store.list_indexed_files())
    finally:
        store.close()
    assert tracked == {"src/alpha.py", "src/pre_edit.py", "src/added.py"}


def test_watch_low_ssd_hard_stops_records_timestamp_and_alerts_ide_until_recovered(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Stop watch immediately on low SSD, save reason/timestamp, and alert MCP IDE tools."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "ssd_repo"
    _seed_repo(repo_root)
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root), "--mode", "fast"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 0
    )

    free_state = {"bytes": 50_000_000_000}
    stop_flag = threading.Event()
    watching_started = threading.Event()
    alert_events: list[WatchBatchEvent] = []
    ssd_halted = threading.Event()

    def _on_ev(ev: WatchBatchEvent) -> None:
        alert_events.append(ev)
        if ev.status == WatchCliStatus.UP_TO_DATE:
            watching_started.set()
        if ev.status == WatchCliStatus.SSD_LOW:
            ssd_halted.set()

    outcome_box: list[Any] = []
    opts = WatchCommandOptions(
        workspace_root=repo_root,
        debounce_ms=25,
        poll_interval_ms=20,
        prefer_watchfiles=False,
        deps_factory=lambda _r: _deps_with_free_fn(lambda: free_state["bytes"]),
        stop_requested=stop_flag.is_set,
        on_event=_on_ev,
    )
    worker = threading.Thread(target=lambda: outcome_box.append(watch_workspace(opts)), daemon=True)
    worker.start()
    try:
        assert watching_started.wait(timeout=4.0)
        time.sleep(0.06)
        free_state["bytes"] = 1024
        (repo_root / "src" / "alpha.py").write_text(
            "def alpha() -> int:\n    return 55\n", encoding="utf-8"
        )
        assert ssd_halted.wait(timeout=4.0)
    finally:
        stop_flag.set()
        worker.join(timeout=3.0)

    outcome = outcome_box[0]
    assert outcome.status == WatchCliStatus.SSD_LOW
    assert outcome.stopped_at is not None
    assert "Insufficient free SSD space" in outcome.stopped_reason

    with McpWorkspaceRuntime(default_root=repo_root) as mcp:
        mcp.configure_auto_index(use_global_storage=True)
        status_text = mcp.index_status(str(repo_root))
        overview_text = mcp.get_repo_overview(workspace_root=str(repo_root))
    assert "Alert: Stopped on" in status_text
    assert "Insufficient free SSD space" in status_text
    assert "[Magallan Alert: Stopped on" in overview_text

    assert (
        run_cli(["sync", "--workspace", str(repo_root)], stdout=io.StringIO(), stderr=io.StringIO())
        == 0
    )
    with McpWorkspaceRuntime(default_root=repo_root) as mcp2:
        mcp2.configure_auto_index(use_global_storage=True)
        cleared_status = mcp2.index_status(str(repo_root))
    assert "Alert:" not in cleared_status
