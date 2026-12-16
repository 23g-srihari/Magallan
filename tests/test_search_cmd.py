"""Tests for magallan search CLI command, Smart AI fallback, --explain, and FTS5 guards."""

import io
import json
from pathlib import Path
from typing import Any

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.storage import (
    SqliteCheckpointStore,
    resolve_workspace_storage_settings,
)
from magallan.app import (
    IndexingDependencies,
    RebuildCommandOptions,
    ZoomCliOptions,
    run_search_cli,
)
from magallan.app.rebuild_command import execute_workspace_rebuild, plan_workspace_rebuild
from magallan.cli.app import run_cli
from magallan.clock import utc_now
from magallan.domain.indexing import IndexingMode, pause_checkpoint, start_checkpoint
from magallan.errors import ModelUnavailableError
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


def test_search_guards_fast_mode_fts_escaping_and_zero_matches(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard empty queries, unindexed/corrupt DBs, punctuation/FTS5 keywords, and no-matches."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "billing.py").write_text(
        "def retry_payment(order_id: str) -> bool:\n    return bool(order_id)\n",
        encoding="utf-8",
    )

    missing_code, _, missing_err = _cli(["search", "--workspace", str(repo_root)])
    assert missing_code == 2
    assert "Pass a search question" in missing_err

    assert _cli(["search", "retry", "--workspace", str(tmp_path / "missing_repo")])[0] == 2
    unindexed_code, unindexed_out, _ = _cli(["search", "retry", "--workspace", str(repo_root)])
    assert unindexed_code == 2
    assert "Run 'magallan index' first" in unindexed_out
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0

    for edge_query in ("?", "a", "NOT found AND error", "zzz_nonexistent_xyz"):
        edge_code, edge_out, _ = _cli(["search", edge_query, "--workspace", str(repo_root)])
        assert edge_code == 0
        assert "No matching code found" in edge_out

    fast_code, fast_out, _ = _cli(["search", "retry_payment", "--workspace", str(repo_root)])
    assert fast_code == 0
    assert "retry_payment" in fast_out

    _, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    db_path.write_bytes(b"corrupt")
    assert _cli(["search", "retry_payment", "--workspace", str(repo_root)])[0] == 1


def test_search_smart_hybrid_explain_offline_fallback_and_paused_alert(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Run Smart hybrid search with --explain, offline AI fallback, and paused checkpoint alert."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "smart_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "payments.py").write_text(
        "def retry_payment(order_id: str) -> bool:\n    return bool(order_id)\n",
        encoding="utf-8",
    )

    plan = plan_workspace_rebuild(
        RebuildCommandOptions(
            workspace_root=repo_root,
            use_local=True,
            deps_factory=lambda _r: _smart_deps(),
        )
    )
    rebuilt = execute_workspace_rebuild(
        plan,
        RebuildCommandOptions(
            workspace_root=repo_root,
            use_local=True,
            requested_mode="smart",
            deps_factory=lambda _r: _smart_deps(),
        ),
    )
    assert rebuilt.embedded_symbols > 0

    outcome = run_search_cli(
        ZoomCliOptions(
            workspace_root=repo_root,
            target_or_query="retry_payment",
            use_local=True,
            max_tokens=800,
            explain=True,
            embedder_builder=lambda cfg: FastEmbedAdapter(
                cfg, model_factory=lambda **_kw: _ConfigurableEmbedBackend()
            ),
            reranker_builder=lambda _cfg: None,  # type: ignore[arg-type,return-value]
        )
    )
    assert outcome.status.value == "ok"
    assert outcome.token_count <= 800
    assert "Explain (ranking breakdown):" in outcome.rendered_text

    def _broken_embedder(_cfg: Any) -> Any:
        raise ModelUnavailableError("offline model missing")

    fallback = run_search_cli(
        ZoomCliOptions(
            workspace_root=repo_root,
            target_or_query="retry_payment",
            use_local=True,
            embedder_builder=_broken_embedder,
        )
    )
    assert fallback.status.value == "ok"
    assert "Local AI model unavailable" in fallback.rendered_text

    cfg, _, _ = resolve_workspace_storage_settings(repo_root, use_local=True)
    with SqliteCheckpointStore(repo_root, cfg) as store:
        cp = start_checkpoint(IndexingMode.SHORT_CARD_AI, total_files=10, updated_at=utc_now())
        store.save_checkpoint(pause_checkpoint(cp, note="Paused by user.", updated_at=utc_now()))

    paused_code, paused_json, _ = _cli(
        [
            "search",
            "retry_payment",
            "--workspace",
            str(repo_root),
            "--local",
            "--explain",
            "--json",
        ]
    )
    assert paused_code == 0
    payload = json.loads(paused_json)
    assert payload["status"] == "ok"
    assert "Magallan Alert:" in payload["rendered_text"]
