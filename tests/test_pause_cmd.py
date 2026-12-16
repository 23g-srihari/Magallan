"""Tests for magallan pause cross-process signaling and all checkpoint edge cases."""

import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from magallan.adapters.storage import SqliteCheckpointStore, resolve_workspace_storage_settings
from magallan.app._indexing_phase1 import is_pause_signaled
from magallan.app.pause_command import PauseCommandOptions, pause_workspace
from magallan.cli import run_cli
from magallan.domain.indexing import (
    CheckpointStatus,
    IndexingMode,
    PauseCliStatus,
    complete_checkpoint,
    fail_checkpoint,
    start_checkpoint,
)


def _cli(args: list[str]) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    code = run_cli(args, stdout=out_buf, stderr=err_buf)
    return code, out_buf.getvalue(), err_buf.getvalue()


def test_pause_unindexed_invalid_and_corrupt_guards(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Keep unindexed folders clean while guarding invalid paths and corrupt DBs."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "fresh_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "app.py").write_text(
        "def main() -> int:\n    return 1\n", encoding="utf-8"
    )

    code, out_text, _ = _cli(["pause", "--workspace", str(repo_root)])
    assert code == 0
    assert "not indexed yet" in out_text
    assert not data_home.exists()

    json_code, json_text, _ = _cli(["pause", "--workspace", str(repo_root), "--json"])
    assert json_code == 0
    assert json.loads(json_text)["status"] == "not-indexed"

    assert _cli(["pause", "--workspace", str(tmp_path / "missing_repo")])[0] == 2

    _, _, corrupt_db = resolve_workspace_storage_settings(repo_root, use_local=True)
    corrupt_db.parent.mkdir(parents=True, exist_ok=True)
    corrupt_db.write_bytes(b"corrupt")
    assert _cli(["pause", "--workspace", str(repo_root), "--local"])[0] == 1


def test_pause_active_job_idempotency_completed_and_failed_preservation(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Pause RUNNING checkpoints cleanly while preserving COMPLETED and FAILED states."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "active_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "app.py").write_text(
        "def main() -> int:\n    return 1\n", encoding="utf-8"
    )

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    done_code, done_text, _ = _cli(["pause", "--workspace", str(repo_root)])
    assert done_code == 0
    assert "already complete" in done_text

    cfg, _, _ = resolve_workspace_storage_settings(repo_root, use_local=False)
    cp_store = SqliteCheckpointStore(repo_root, settings=cfg)
    assert cp_store.load_checkpoint() is not None
    assert cp_store.load_checkpoint().status == CheckpointStatus.COMPLETED  # type: ignore[union-attr]

    running_cp = start_checkpoint(
        IndexingMode.SHORT_CARD_AI, total_files=20, updated_at=datetime.now(UTC)
    ).model_copy(
        update={
            "phase": 2,
            "processed_files": 20,
            "total_symbols": 100,
            "embedded_symbols": 45,
            "last_symbol_id": "sym_45",
        }
    )
    cp_store.save_checkpoint(running_cp)

    code1, text1, _ = _cli(["pause", "--workspace", str(repo_root)])
    assert code1 == 0
    assert "Smart" in text1
    assert "phase 2/2 (45.0%)" in text1
    assert "magallan resume" in text1
    assert "symbols" not in text1.lower()
    assert is_pause_signaled(cp_store, None) is True

    saved = cp_store.load_checkpoint()
    assert saved is not None
    assert saved.status == CheckpointStatus.PAUSED
    assert saved.last_symbol_id == "sym_45"

    again_res = pause_workspace(PauseCommandOptions(workspace_root=repo_root))
    assert again_res.status == PauseCliStatus.ALREADY_PAUSED
    assert again_res.progress_pct == 45.0

    failed_cp = fail_checkpoint(
        complete_checkpoint(running_cp, updated_at=datetime.now(UTC)),
        updated_at=datetime.now(UTC),
        note="Insufficient free SSD space",
    )
    cp_store.save_checkpoint(failed_cp)
    stopped_res = pause_workspace(PauseCommandOptions(workspace_root=repo_root))
    assert stopped_res.status == PauseCliStatus.ALREADY_STOPPED
    assert "Insufficient free SSD space" in stopped_res.message
    assert cp_store.load_checkpoint().status == CheckpointStatus.FAILED  # type: ignore[union-attr]
