"""Tests for magallan resume covering active locks, crash/SSD recovery, and mode locks."""

import io
import json
from datetime import UTC, datetime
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
    McpWorkspaceRuntime,
    PauseCommandOptions,
    ResumeCommandOptions,
    pause_workspace,
    resume_workspace,
)
from magallan.cli import run_cli
from magallan.domain.indexing import (
    CheckpointStatus,
    IndexingMode,
    ResumeCliStatus,
    fail_checkpoint,
    start_checkpoint,
)
from tests.test_multicore_and_gpu_burst import _ConfigurableEmbedBackend, _FakeCodeParser


def _cli(args: list[str]) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    code = run_cli(args, stdout=out_buf, stderr=err_buf)
    return code, out_buf.getvalue(), err_buf.getvalue()


def _smart_deps(free_bytes: int = 50_000_000_000) -> IndexingDependencies:
    return IndexingDependencies(
        parser=_FakeCodeParser(),
        embedder_factory=lambda cfg, _probe: FastEmbedAdapter(
            cfg, model_factory=lambda **_kw: _ConfigurableEmbedBackend()
        ),
        free_bytes_fn=lambda: free_bytes,
    )


def test_resume_unindexed_complete_corrupt_and_active_lock_guards(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard unindexed, already-complete, corrupt DBs, and live WorkspaceJobLock conflicts."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "guard_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "app.py").write_text(
        "def main() -> int:\n    return 1\n", encoding="utf-8"
    )

    code0, out0, _ = _cli(["resume", "--workspace", str(repo_root)])
    assert code0 == 2
    assert "Run 'magallan index' first" in out0
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    done_code, done_out, _ = _cli(["resume", "--workspace", str(repo_root)])
    assert done_code == 0
    assert "already complete" in done_out

    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    cp_store = SqliteCheckpointStore(repo_root, settings=cfg)
    cp_store.save_checkpoint(
        start_checkpoint(IndexingMode.INSTANT, total_files=5, updated_at=datetime.now(UTC))
    )

    with WorkspaceJobLock(db_path) as acquired:
        assert acquired is True
        busy_code, busy_json, _ = _cli(["resume", "--workspace", str(repo_root), "--json"])
        assert busy_code == 2
        assert json.loads(busy_json)["status"] == "already-running"

    crash_res = resume_workspace(
        ResumeCommandOptions(workspace_root=repo_root, deps_factory=lambda _r: _smart_deps())
    )
    assert crash_res.status == ResumeCliStatus.RESUMED
    assert crash_res.total_files == 1

    _, _, local_db = resolve_workspace_storage_settings(repo_root, use_local=True)
    local_db.parent.mkdir(parents=True, exist_ok=True)
    local_db.write_bytes(b"corrupt")
    assert _cli(["resume", "--workspace", str(repo_root), "--local"])[0] == 1


def test_resume_paused_with_edits_mode_lock_and_ssd_recovery_clears_ide_alert(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Resume paused/failed Smart jobs, apply edits made while paused, and clear IDE alerts."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "smart_resume_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "alpha.py").write_text(
        "def alpha() -> int:\n    return 1\n", encoding="utf-8"
    )
    (repo_root / "src" / "beta.py").write_text(
        "def beta() -> int:\n    return 2\n", encoding="utf-8"
    )

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    cfg, _, _ = resolve_workspace_storage_settings(repo_root, use_local=False)
    cp_store = SqliteCheckpointStore(repo_root, settings=cfg)
    cp_store.save_checkpoint(
        start_checkpoint(IndexingMode.INSTANT, total_files=2, updated_at=datetime.now(UTC))
    )
    assert pause_workspace(PauseCommandOptions(workspace_root=repo_root)).status.value == "paused"

    (repo_root / "src" / "beta.py").unlink()
    (repo_root / "src" / "gamma.py").write_text(
        "def gamma() -> int:\n    return 3\n", encoding="utf-8"
    )

    upgraded = resume_workspace(
        ResumeCommandOptions(
            workspace_root=repo_root,
            requested_mode="smart",
            deps_factory=lambda _r: _smart_deps(),
        )
    )
    assert upgraded.status == ResumeCliStatus.RESUMED
    assert upgraded.mode == "smart"
    assert upgraded.total_files == 2
    assert upgraded.embedded_symbols > 0

    cp_store.save_checkpoint(
        fail_checkpoint(
            start_checkpoint(
                IndexingMode.SHORT_CARD_AI, total_files=2, updated_at=datetime.now(UTC)
            ),
            updated_at=datetime.now(UTC),
            note="Insufficient free SSD space",
        )
    )
    downgrade = resume_workspace(
        ResumeCommandOptions(
            workspace_root=repo_root,
            requested_mode="fast",
            deps_factory=lambda _r: _smart_deps(),
        )
    )
    assert downgrade.status == ResumeCliStatus.MODE_LOCKED

    still_low = resume_workspace(
        ResumeCommandOptions(
            workspace_root=repo_root,
            deps_factory=lambda _r: _smart_deps(free_bytes=1024),
        )
    )
    assert still_low.status == ResumeCliStatus.FAILED
    assert "Insufficient free SSD space" in still_low.message

    recovered = resume_workspace(
        ResumeCommandOptions(
            workspace_root=repo_root,
            deps_factory=lambda _r: _smart_deps(free_bytes=50_000_000_000),
        )
    )
    assert recovered.status == ResumeCliStatus.RESUMED
    assert cp_store.load_checkpoint().status == CheckpointStatus.COMPLETED  # type: ignore[union-attr]

    with McpWorkspaceRuntime(default_root=repo_root) as mcp:
        mcp.configure_auto_index(use_global_storage=True)
        assert "Alert:" not in mcp.index_status(str(repo_root))

    help_code, detail_help, _ = _cli(["help", "detail"])
    assert help_code == 0
    for cmd_name in ("index", "sync", "watch", "pause", "resume"):
        assert f"magallan {cmd_name}" in detail_help
