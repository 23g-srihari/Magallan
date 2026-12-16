"""Tests for manual magallan compact, auto-compaction triggers, and SSD/lock guards."""

import io
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.storage import (
    WorkspaceJobLock,
    resolve_workspace_storage_settings,
    should_auto_compact_db,
)
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.app import (
    CompactCommandOptions,
    IndexingDependencies,
    RebuildCommandOptions,
    compact_workspace,
    execute_workspace_rebuild,
    plan_workspace_rebuild,
)
from magallan.app.compact_command import maybe_auto_compact_workspace
from magallan.cli import run_cli
from magallan.domain.indexing import CompactCliStatus
from tests.test_multicore_and_gpu_burst import _ConfigurableEmbedBackend, _FakeCodeParser


def _cli(args: list[str]) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    code = run_cli(args, stdout=out_buf, stderr=err_buf)
    return code, out_buf.getvalue(), err_buf.getvalue()


def _smart_deps(free_bytes: int = 50_000_000_000) -> IndexingDependencies:
    return IndexingDependencies(
        parser=_FakeCodeParser(),
        embedder_factory=lambda cfg, _p: FastEmbedAdapter(
            cfg, model_factory=lambda **_kw: _ConfigurableEmbedBackend()
        ),
        free_bytes_fn=lambda: free_bytes,
    )


def test_compact_guards_unindexed_invalid_corrupt_lock_and_low_ssd(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard missing/unindexed repos, corrupt DBs, active locks, and low SSD cleanly."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "guard_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "app.py").write_text("def app() -> int:\n    return 1\n", encoding="utf-8")

    unindexed_code, unindexed_out, _ = _cli(["compact", "--workspace", str(repo_root)])
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_out
    assert not data_home.exists()

    assert _cli(["compact", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0

    _cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    low_ssd = compact_workspace(
        CompactCommandOptions(workspace_root=repo_root, free_bytes_fn=lambda: 1024)
    )
    assert low_ssd.status == CompactCliStatus.FAILED
    assert "Insufficient free SSD space" in low_ssd.message
    assert db_path.exists()

    with WorkspaceJobLock(db_path) as acquired:
        assert acquired is True
        lock_code, lock_json, _ = _cli(["compact", "--workspace", str(repo_root), "--json"])
        assert lock_code == 2
        assert json.loads(lock_json)["status"] == "already-running"

    _, _, local_db = resolve_workspace_storage_settings(repo_root, use_local=True)
    local_db.parent.mkdir(parents=True, exist_ok=True)
    local_db.write_bytes(b"corrupt")
    assert _cli(["compact", "--workspace", str(repo_root), "--local"])[0] == 1


def test_compact_shrinks_bloated_db_preserves_vectors_and_triggers_auto_compact(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Reclaim deleted-page bloat, keep AI vectors intact, and trigger auto-compaction."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "bloat_repo"
    (repo_root / "src").mkdir(parents=True)
    for idx in range(5):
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
        conn.execute("CREATE TABLE _bloat_pad (payload BLOB)")
        conn.executemany(
            "INSERT INTO _bloat_pad (payload) VALUES (?)",
            [(b"x" * 65536,) for _ in range(30)],
        )
        conn.execute("DROP TABLE _bloat_pad")
        conn.commit()

    assert should_auto_compact_db(db_path, cfg) is True
    compacted_code, compacted_out, _ = _cli(["compact", "--workspace", str(repo_root)])
    assert compacted_code == 0
    assert "Magallan Compact" in compacted_out
    assert "saved" in compacted_out
    assert "symbols" not in compacted_out.lower()
    assert should_auto_compact_db(db_path, cfg) is False

    health = inspect_db_readonly(db_path, cfg)
    assert health.is_healthy is True
    assert health.embedded_symbols == rebuilt.embedded_symbols

    again_code, again_json, _ = _cli(["compact", "--workspace", str(repo_root), "--json"])
    assert again_code == 0
    assert json.loads(again_json)["status"] == "already-compact"

    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute("CREATE TABLE _bloat_pad (payload BLOB)")
        conn.executemany(
            "INSERT INTO _bloat_pad (payload) VALUES (?)",
            [(b"y" * 65536,) for _ in range(25)],
        )
        conn.execute("DROP TABLE _bloat_pad")
        conn.commit()
    assert maybe_auto_compact_workspace(repo_root, cfg, free_bytes_fn=lambda: 50_000_000_000)
    assert should_auto_compact_db(db_path, cfg) is False
