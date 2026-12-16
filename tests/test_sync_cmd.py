"""Tests for magallan sync whole-repo catch-up, mode lock, path sync, and SSD guards."""

import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.storage import (
    SqliteCheckpointStore,
    SqliteIndexStore,
    resolve_workspace_storage_settings,
)
from magallan.app.index_command import (
    IndexCommandOptions,
    execute_workspace_index,
    plan_workspace_index,
)
from magallan.app.indexing_service import IndexingDependencies
from magallan.app.sync_command import SyncCommandOptions, sync_workspace
from magallan.cli import run_cli
from magallan.domain.indexing import CheckpointStatus, IndexingMode, SyncCliStatus, start_checkpoint
from magallan.errors import ModelUnavailableError
from tests.test_multicore_and_gpu_burst import _ConfigurableEmbedBackend, _FakeCodeParser


def _seed_repo(repo_root: Path) -> None:
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "alpha.py").write_text(
        "def alpha() -> int:\n    return 1\n", encoding="utf-8"
    )
    (repo_root / "src" / "beta.py").write_text(
        "def beta() -> int:\n    return 2\n", encoding="utf-8"
    )


def _smart_deps(free_bytes: int = 50_000_000_000) -> IndexingDependencies:
    return IndexingDependencies(
        parser=_FakeCodeParser(),
        embedder_factory=lambda cfg, _probe: FastEmbedAdapter(
            cfg, model_factory=lambda **_kw: _ConfigurableEmbedBackend()
        ),
        free_bytes_fn=lambda: free_bytes,
    )


def _cli(args: list[str]) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    code = run_cli(args, stdout=out_buf, stderr=err_buf)
    return code, out_buf.getvalue(), err_buf.getvalue()


def test_sync_requires_index_first_then_syncs_and_stays_up_to_date(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Require magallan index first on unindexed repos, then sync edits and stay up to date."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    assert _cli(["sync", "--workspace", str(empty_repo)])[0] == 2
    assert not data_home.exists()

    repo_root = tmp_path / "fresh_repo"
    _seed_repo(repo_root)
    unindexed_code, unindexed_text, _ = _cli(["sync", "--workspace", str(repo_root)])
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_text
    assert not data_home.exists()

    json_code, json_text, _ = _cli(["sync", "--workspace", str(repo_root), "--json"])
    assert json_code == 2
    assert json.loads(json_text)["status"] == "not-indexed"
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    (repo_root / "src" / "gamma.py").write_text(
        "def gamma() -> int:\n    return 3\n", encoding="utf-8"
    )

    first_code, rendered, _ = _cli(["sync", "--workspace", str(repo_root)])
    assert first_code == 0
    assert "Magallan Sync Complete" in rendered
    assert "1 updated" in rendered
    assert "symbols" not in rendered.lower()
    assert not (repo_root / ".magallan").exists()

    second_code, second_text, _ = _cli(["sync", "--workspace", str(repo_root)])
    assert second_code == 0
    assert "Already up to date (3 files, 0 changed)" in second_text

    assert (
        run_cli(
            ["sync", "--workspace", str(tmp_path / "missing")],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 2
    )


def test_sync_after_uninit_edits_deletes_gitignore_and_init_flow(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Catch all edits, additions, deletes, and gitignore updates after uninit then init."""
    data_home = tmp_path / "appdata"
    fake_home = tmp_path / "home"
    fake_roaming = tmp_path / "roaming"
    fake_home.mkdir(parents=True, exist_ok=True)
    fake_roaming.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    monkeypatch.setenv("APPDATA", str(fake_roaming))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake_home / ".config"))
    repo_root = tmp_path / "flow_repo"
    (repo_root / ".git").mkdir(parents=True)
    _seed_repo(repo_root)
    (repo_root / "src" / "temp_ignored.py").write_text(
        "def temp_fn() -> int:\n    return 0\n", encoding="utf-8"
    )

    assert (
        run_cli(["init", "--workspace", str(repo_root)], stdout=io.StringIO(), stderr=io.StringIO())
        == 0
    )
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root), "--mode", "fast"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 0
    )
    assert (
        run_cli(
            ["uninit", "--workspace", str(repo_root)], stdout=io.StringIO(), stderr=io.StringIO()
        )
        == 0
    )

    (repo_root / "src" / "alpha.py").write_text(
        "def alpha() -> int:\n    return 99\n", encoding="utf-8"
    )
    (repo_root / "src" / "beta.py").unlink()
    (repo_root / "src" / "gamma.py").write_text(
        "def gamma() -> int:\n    return 3\n", encoding="utf-8"
    )
    (repo_root / ".gitignore").write_text("src/temp_ignored.py\n", encoding="utf-8")

    assert (
        run_cli(["init", "--workspace", str(repo_root)], stdout=io.StringIO(), stderr=io.StringIO())
        == 0
    )
    json_out = io.StringIO()
    assert (
        run_cli(
            ["sync", "--workspace", str(repo_root), "--json"], stdout=json_out, stderr=io.StringIO()
        )
        == 0
    )
    payload = json.loads(json_out.getvalue())
    assert payload["status"] == "synced"
    assert payload["mode"] == "fast"
    assert payload["parsed_files"] == 2
    assert payload["deleted_files"] == 2
    assert payload["total_files"] == 2

    cfg, _, _ = resolve_workspace_storage_settings(repo_root, use_local=False)
    store = SqliteIndexStore(repo_root, settings=cfg)
    try:
        tracked = set(store.list_indexed_files())
    finally:
        store.close()
    assert tracked == {"src/alpha.py", "src/gamma.py"}


def test_sync_mode_lock_smart_vectors_and_500mb_ssd_buffer_guard(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Lock Fast to Fast and Smart to Smart while checking SSD buffer and offline safety."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    fast_repo = tmp_path / "fast_locked"
    _seed_repo(fast_repo)
    fast_plan = plan_workspace_index(
        IndexCommandOptions(workspace_root=fast_repo, deps_factory=lambda _r: _smart_deps())
    )
    execute_workspace_index(
        fast_plan,
        IndexCommandOptions(
            workspace_root=fast_repo, requested_mode="fast", deps_factory=lambda _r: _smart_deps()
        ),
    )
    fast_sync = sync_workspace(
        SyncCommandOptions(workspace_root=fast_repo, deps_factory=lambda _r: _smart_deps())
    )
    assert fast_sync.status == SyncCliStatus.UP_TO_DATE
    assert fast_sync.mode == "fast"

    locked_out = io.StringIO()
    assert (
        run_cli(
            ["sync", "--workspace", str(fast_repo), "--mode", "smart", "--json"],
            stdout=locked_out,
            stderr=io.StringIO(),
        )
        == 2
    )
    assert json.loads(locked_out.getvalue())["status"] == "mode-locked"

    smart_repo = tmp_path / "smart_locked"
    _seed_repo(smart_repo)
    smart_plan = plan_workspace_index(
        IndexCommandOptions(workspace_root=smart_repo, deps_factory=lambda _r: _smart_deps())
    )
    init_smart = execute_workspace_index(
        smart_plan,
        IndexCommandOptions(
            workspace_root=smart_repo,
            requested_mode="smart",
            deps_factory=lambda _r: _smart_deps(),
        ),
    )
    assert init_smart.mode == "smart"

    (smart_repo / "src" / "delta.py").write_text(
        "def delta() -> int:\n    return 4\n", encoding="utf-8"
    )
    low_ssd = sync_workspace(
        SyncCommandOptions(
            workspace_root=smart_repo,
            deps_factory=lambda _r: _smart_deps(free_bytes=200_000_000),
        )
    )
    assert low_ssd.status == SyncCliStatus.FAILED
    assert "Insufficient free SSD space" in low_ssd.message

    smart_keep = sync_workspace(
        SyncCommandOptions(workspace_root=smart_repo, deps_factory=lambda _r: _smart_deps())
    )
    assert smart_keep.status == SyncCliStatus.SYNCED
    assert smart_keep.mode == "smart"
    assert smart_keep.embedded_symbols > 0

    downgrade_attempt = sync_workspace(
        SyncCommandOptions(
            workspace_root=smart_repo,
            requested_mode="fast",
            deps_factory=lambda _r: _smart_deps(),
        )
    )
    assert downgrade_attempt.status == SyncCliStatus.MODE_LOCKED

    (smart_repo / "src" / "epsilon.py").write_text(
        "def epsilon() -> int:\n    return 5\n", encoding="utf-8"
    )

    def _broken(_cfg: Any, _probe: Any) -> Any:
        raise ModelUnavailableError("offline")

    offline_res = sync_workspace(
        SyncCommandOptions(
            workspace_root=smart_repo,
            deps_factory=lambda _r: IndexingDependencies(
                parser=_FakeCodeParser(),
                embedder_factory=_broken,
                free_bytes_fn=lambda: 50_000_000_000,
            ),
        )
    )
    assert offline_res.status == SyncCliStatus.FAILED
    assert offline_res.total_files == 4


def test_sync_targeted_paths_outside_guard_paused_and_corrupt_db(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Support targeted file/dir sync while guarding outside paths, paused runs, and corrupt DB."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "paths_repo"
    _seed_repo(repo_root)
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root), "--local", "--mode", "fast"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 0
    )

    (repo_root / "src" / "alpha.py").write_text(
        "def alpha() -> int:\n    return 42\n", encoding="utf-8"
    )
    (repo_root / "src" / "beta.py").unlink()
    path_out = io.StringIO()
    assert (
        run_cli(
            ["sync", "src", "--workspace", str(repo_root), "--local", "--json"],
            stdout=path_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    path_payload = json.loads(path_out.getvalue())
    assert path_payload["scope"] == "paths"
    assert path_payload["parsed_files"] == 1
    assert path_payload["deleted_files"] == 1

    outside_err = io.StringIO()
    assert (
        run_cli(
            ["sync", "../outside.py", "--workspace", str(repo_root), "--local"],
            stdout=io.StringIO(),
            stderr=outside_err,
        )
        == 2
    )
    assert "must stay inside workspace" in outside_err.getvalue()

    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=True)
    cp_store = SqliteCheckpointStore(repo_root, settings=cfg)
    paused_cp = start_checkpoint(
        IndexingMode.INSTANT, total_files=2, updated_at=datetime.now(UTC)
    ).model_copy(update={"status": CheckpointStatus.PAUSED})
    cp_store.save_checkpoint(paused_cp)
    assert (
        run_cli(
            ["sync", "--workspace", str(repo_root), "--local"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 2
    )

    db_path.write_bytes(b"corrupt")
    assert (
        run_cli(
            ["sync", "--workspace", str(repo_root), "--local"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 1
    )
