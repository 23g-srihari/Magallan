"""Tests for magallan where CLI command, file:line locations, limits, and FTS5 guards."""

import io
import json
from pathlib import Path
from typing import Any

from magallan.adapters.storage import SqliteCheckpointStore, resolve_workspace_storage_settings
from magallan.cli.app import run_cli
from magallan.clock import utc_now
from magallan.domain.indexing import IndexingMode, pause_checkpoint, start_checkpoint


def _cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    code = run_cli(argv, stdout=out, stderr=err, stdin=io.StringIO(""))
    return code, out.getvalue(), err.getvalue()


def test_where_guards_empty_punctuation_unindexed_corrupt_and_no_matches(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard empty query, unindexed/corrupt DBs, punctuation/FTS5 reserved words, and 0 hits."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "errors.py").write_text(
        'HTTP_429 = "rate limited"\n',
        encoding="utf-8",
    )

    missing_code, _, missing_err = _cli(["where", "--workspace", str(repo_root)])
    assert missing_code == 2
    assert "Pass an exact name" in missing_err

    assert _cli(["where", "HTTP_429", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    unindexed_code, unindexed_out, _ = _cli(["where", "HTTP_429", "--workspace", str(repo_root)])
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_out
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0

    for edge_query in ("?", "a", "NOT found AND error", "zzz_missing_xyz"):
        edge_code, edge_out, _ = _cli(["where", edge_query, "--workspace", str(repo_root)])
        assert edge_code == 0
        assert "No exact locations found" in edge_out

    _, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    db_path.write_bytes(b"corrupt")
    assert _cli(["where", "HTTP_429", "--workspace", str(repo_root)])[0] == 1


def test_where_exact_locations_limit_truncation_paused_alert_and_json(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Return file:line hits across src/tests, honor --limit/--max-tokens, and show pause alert."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "where_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "tests").mkdir(parents=True)
    for idx in range(6):
        (repo_root / "src" / f"mod_{idx}.py").write_text(
            f'def handle_{idx}() -> str:\n    return "HTTP_429"\n',
            encoding="utf-8",
        )
    (repo_root / "tests" / "test_mod.py").write_text(
        'def test_rate() -> None:\n    assert "HTTP_429"\n',
        encoding="utf-8",
    )

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast", "--local"])[0] == 0

    hit_code, hit_out, _ = _cli(["where", "HTTP_429", "--workspace", str(repo_root), "--local"])
    assert hit_code == 0
    assert "src/mod_0.py" in hit_out
    assert "tests/test_mod.py" in hit_out

    lim_code, lim_json, _ = _cli(
        [
            "where",
            "HTTP_429",
            "--limit",
            "2",
            "--max-tokens",
            "120",
            "--workspace",
            str(repo_root),
            "--local",
            "--json",
        ]
    )
    assert lim_code == 0
    payload = json.loads(lim_json)
    assert payload["status"] == "ok"
    assert payload["item_count"] <= 2
    assert payload["token_count"] <= 120

    cfg, _, _ = resolve_workspace_storage_settings(repo_root, use_local=True)
    with SqliteCheckpointStore(repo_root, cfg) as store:
        cp = start_checkpoint(IndexingMode.INSTANT, total_files=10, updated_at=utc_now())
        store.save_checkpoint(pause_checkpoint(cp, note="Paused by user.", updated_at=utc_now()))

    paused_code, paused_out, _ = _cli(
        ["where", "HTTP_429", "--workspace", str(repo_root), "--local"]
    )
    assert paused_code == 0
    assert "Magallan Alert:" in paused_out
