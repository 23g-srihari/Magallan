"""End-to-end and edge-case tests for global workspace listing (magallan workspaces)."""

import io
import json
import shutil
from pathlib import Path
from typing import Any

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.storage import (
    create_db_backup,
    list_stored_workspaces,
    resolve_workspace_storage_settings,
)
from magallan.app import IndexingDependencies, IndexingService
from magallan.cli import run_cli
from magallan.domain.indexing import IndexingMode, WorkspaceEntryStatus, format_bytes_human
from tests.test_multicore_and_gpu_burst import _ConfigurableEmbedBackend, _FakeCodeParser


def test_workspaces_empty_missing_root_and_size_formatting(tmp_path: Path) -> None:
    """Return empty output without creating folders when AppData indexes dir is absent."""
    assert format_bytes_human(0) == "0 B"
    assert format_bytes_human(2048) == "2.0 KB"
    assert format_bytes_human(2 * 1024 * 1024) == "2.0 MB"
    assert format_bytes_human(3 * 1024 * 1024 * 1024) == "3.00 GB"

    absent_data = tmp_path / "never_created"
    assert list_stored_workspaces(data_dir_override=absent_data) == ()
    assert not absent_data.exists()


def test_workspaces_cli_empty_and_populated_edge_cases(tmp_path: Path, monkeypatch: Any) -> None:
    """List Fast, Smart AI, missing-repo, corrupt-db, and orphan workspaces safely."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))

    empty_out, empty_err = io.StringIO(), io.StringIO()
    assert run_cli(["workspaces"], stdout=empty_out, stderr=empty_err) == 0
    assert "No indexed repositories found" in empty_out.getvalue()

    empty_json_out, _ = io.StringIO(), io.StringIO()
    assert run_cli(["workspaces", "--json"], stdout=empty_json_out, stderr=empty_err) == 0
    assert json.loads(empty_json_out.getvalue()) == []

    fast_repo = tmp_path / "alpha_fast"
    smart_repo = tmp_path / "beta_smart"
    gone_repo = tmp_path / "gamma_deleted"
    for repo_dir in (fast_repo, smart_repo, gone_repo):
        (repo_dir / "src").mkdir(parents=True)
        (repo_dir / "src" / "main.py").write_text(
            "def run() -> int:\n    return 7\n", encoding="utf-8"
        )

    fast_cfg, _, fast_db = resolve_workspace_storage_settings(
        fast_repo, data_dir_override=data_home
    )
    with IndexingService(
        fast_repo,
        settings=fast_cfg,
        deps=IndexingDependencies(parser=_FakeCodeParser(), free_bytes_fn=lambda: 50_000_000_000),
    ) as svc:
        svc.index(IndexingMode.INSTANT)
        create_db_backup(fast_repo, settings=fast_cfg, free_bytes_fn=lambda: 50_000_000_000)

    smart_cfg, _, _ = resolve_workspace_storage_settings(smart_repo, data_dir_override=data_home)
    with IndexingService(
        smart_repo,
        settings=smart_cfg,
        deps=IndexingDependencies(
            parser=_FakeCodeParser(),
            embedder_factory=lambda cfg, _p: FastEmbedAdapter(
                cfg, model_factory=lambda **_m: _ConfigurableEmbedBackend()
            ),
            free_bytes_fn=lambda: 50_000_000_000,
        ),
    ) as svc:
        svc.index(IndexingMode.SHORT_CARD_AI)

    gone_cfg, _, _ = resolve_workspace_storage_settings(gone_repo, data_dir_override=data_home)
    with IndexingService(
        gone_repo,
        settings=gone_cfg,
        deps=IndexingDependencies(parser=_FakeCodeParser(), free_bytes_fn=lambda: 50_000_000_000),
    ) as svc:
        svc.index(IndexingMode.INSTANT)
    shutil.rmtree(gone_repo)

    corrupt_dir = data_home / "indexes" / "broken-000011112222"
    corrupt_dir.mkdir(parents=True)
    (corrupt_dir / "index.db").write_bytes(b"broken-sqlite")
    (data_home / "indexes" / "stray_file.txt").write_text("ignore", encoding="utf-8")

    out, err = io.StringIO(), io.StringIO()
    assert run_cli(["workspaces"], stdout=out, stderr=err) == 0
    table = out.getvalue()
    assert err.getvalue() == ""
    assert "alpha_fast" in table
    assert "Fast" in table
    assert "beta_smart" in table
    assert "Smart AI" in table
    assert "gamma_deleted" in table
    assert "[missing-repo]" in table
    assert "[corrupt-db]" in table
    assert "magallan prune --dry-run" in table

    json_out = io.StringIO()
    assert run_cli(["workspaces", "--json"], stdout=json_out, stderr=io.StringIO()) == 0
    payload = json.loads(json_out.getvalue())
    statuses = {row["folder_key"]: row for row in payload}
    assert len(payload) == 4
    assert statuses["broken-000011112222"]["status"] == WorkspaceEntryStatus.CORRUPT_DB.value
    assert statuses[fast_db.parent.name]["size_bytes"] > fast_db.stat().st_size
