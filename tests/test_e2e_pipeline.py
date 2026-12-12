"""Unified Steps 1-5.3 end-to-end tests from fresh DB creation to AI search and self-heal."""

import shutil
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from magallan.adapters.parsing.tree_sitter_parser import TreeSitterCodeParser
from magallan.adapters.storage import SqliteIndexStore, SqliteVectorIndex
from magallan.app import HybridSearchService
from magallan.config import MagallanSettings, load_settings
from magallan.domain.contracts import (
    IndexStatusReason,
    RerankCandidate,
    RerankResult,
    SymbolChunk,
    SymbolVectorInput,
)
from magallan.domain.retrieval import format_symbol_embedding_text

TIME_T1 = datetime(2026, 12, 12, 10, 0, 0, tzinfo=UTC)
TIME_T2 = TIME_T1 + timedelta(minutes=2)

PYTHON_AUTH_V1 = (
    "import hashlib\n\n"
    "def hash_token(secret: str) -> str:\n"
    '    """Hash API bearer token with SHA-256."""\n'
    "    return hashlib.sha256(secret.encode()).hexdigest()\n\n"
    "def revoke_stale_sessions(store, tenant_id: str) -> int:\n"
    '    """Invalidate expired user sessions across all tenant devices."""\n'
    "    token_key = hash_token(tenant_id)\n"
    "    return store.purge(token_key)\n"
)

PYTHON_AUTH_SHIFTED = "\n\n\n" + PYTHON_AUTH_V1

PYTHON_AUTH_EDITED = PYTHON_AUTH_SHIFTED.replace(
    "return store.purge(token_key)",
    "return store.purge_strict(token_key)",
)

TS_GATEWAY = (
    "import { verifyJwt } from './auth';\n\n"
    "export function routePaymentWebhook(eventId: string, body: string): boolean {\n"
    "  // Deduplicate Stripe billing webhook retries safely.\n"
    "  return verifyJwt(eventId) && body.length > 0;\n"
    "}\n"
)

RUST_WAL = (
    "pub fn repair_wal_checkpoint(wal_path: &str) -> bool {\n"
    "    // Rebuild corrupt SQLite write ahead log frames safely.\n"
    "    !wal_path.is_empty()\n"
    "}\n"
)


class DeterministicRepoEmbedder:
    """Deterministic 8-dim embedder distinguishing auth, webhook, and WAL semantics."""

    model_name = "fake/e2e-embedder"
    embedding_dim = 8

    def _vector(self, text: str) -> tuple[float, ...]:
        lowered = text.lower()
        values = [0.05] * 8
        if "revoke" in lowered or "session" in lowered or "invalidate" in lowered:
            values[0] = 1.0
        elif "webhook" in lowered or "stripe" in lowered or "deduplicate" in lowered:
            values[1] = 1.0
        elif "wal" in lowered or "checkpoint" in lowered or "sqlite" in lowered:
            values[2] = 1.0
        else:
            values[3] = 1.0
        return tuple(values)

    def embed_symbols(self, symbols: Sequence[SymbolChunk]) -> tuple[SymbolVectorInput, ...]:
        return tuple(
            SymbolVectorInput(
                symbol_id=sym.symbol_id,
                values=self._vector(format_symbol_embedding_text(sym, max_chars=400)),
            )
            for sym in symbols
        )

    def embed_query(self, query: str) -> tuple[float, ...]:
        return self._vector(query)

    def is_loaded(self) -> bool:
        return True

    def close(self) -> None:
        return None


class DeterministicCardReranker:
    """Deterministic cross-encoder double enforcing card length caps and lexical overlap."""

    model_name = "fake/e2e-reranker"
    max_tokens = 192

    def __init__(self) -> None:
        self.shortlists: list[tuple[RerankCandidate, ...]] = []

    def rerank(
        self, query: str, candidates: Sequence[RerankCandidate], top_k: int | None = None
    ) -> tuple[RerankResult, ...]:
        cap = len(candidates) if top_k is None else min(len(candidates), top_k)
        shortlist = tuple(candidates[:cap])
        self.shortlists.append(shortlist)
        query_terms = [tok for tok in query.lower().split() if len(tok) > 2]
        scored = [
            (
                cand.candidate_id,
                min(0.99, 0.12 * sum(1 for tok in query_terms if tok in cand.text.lower())),
            )
            for cand in shortlist
        ]
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        return tuple(
            RerankResult(candidate_id=cid, rerank_score=score, rank=idx)
            for idx, (cid, score) in enumerate(scored, start=1)
        )

    def is_loaded(self) -> bool:
        return True

    def close(self) -> None:
        return None


def _reset_magallan_db(workspace: Path) -> Path:
    db_dir = workspace / ".magallan"
    if db_dir.exists():
        shutil.rmtree(db_dir)
    return db_dir / "index.db"


def _build_fixture_repo() -> dict[str, str]:
    files = {
        "src/auth/sessions.py": PYTHON_AUTH_V1,
        "web/webhook.ts": TS_GATEWAY,
        "core/wal.rs": RUST_WAL,
    }
    for idx in range(18):
        files[f"src/helpers/decoy_{idx:02d}.py"] = (
            f"def session_audit_{idx:02d}(tenant_id: str) -> bool:\n"
            f'    """Audit cached session state for helper {idx}."""\n'
            f"    return bool(tenant_id)\n"
        )
    return files


def _verify_sync_edit_and_delete(
    parser: TreeSitterCodeParser,
    store: SqliteIndexStore,
    vec_index: SqliteVectorIndex,
) -> None:
    before_vecs = vec_index.count_embedded_vectors()
    shifted_parsed = parser.parse_file(
        "src/auth/sessions.py", PYTHON_AUTH_SHIFTED.encode("utf-8"), TIME_T2
    )
    shift_sync = store.upsert_parsed_file(shifted_parsed)
    assert shift_sync.shifted_count >= 2
    assert shift_sync.embedding_queue_ids == ()
    assert vec_index.count_embedded_vectors() == before_vecs

    edited_parsed = parser.parse_file(
        "src/auth/sessions.py", PYTHON_AUTH_EDITED.encode("utf-8"), TIME_T2
    )
    edit_sync = store.upsert_parsed_file(edited_parsed)
    assert edit_sync.embedding_queue_ids == ("src/auth/sessions.py::revoke_stale_sessions",)
    assert vec_index.count_embedded_vectors() == before_vecs - 1
    assert store.find_code_locations("purge_strict", limit=5)

    ts_symbol_count = len(store.get_file_symbols("web/webhook.ts"))
    assert store.delete_file("web/webhook.ts") is True
    assert store.get_file_symbols("web/webhook.ts") == ()
    assert store.get_file_edges("web/webhook.ts") == ()
    assert vec_index.count_embedded_vectors() == before_vecs - 1 - ts_symbol_count


def _verify_corrupt_recovery(workspace: Path, db_path: Path, settings: MagallanSettings) -> None:
    db_path.write_bytes(b"NOT A SQLITE DATABASE HEADER" * 10)
    with SqliteIndexStore(workspace, settings=settings, clock=lambda: TIME_T2) as healed:
        assert healed.health().status_reason == IndexStatusReason.CORRUPT_DB
        rebuilt_health = healed.bootstrap()
        assert rebuilt_health.status_reason == IndexStatusReason.RECOVERED_CORRUPT_DB
        assert rebuilt_health.is_healthy is True


def test_full_pipeline_reset_index_search_fairness_sync_and_self_heal(tmp_path: Path) -> None:
    """Exercise Steps 1-5.3 end-to-end: DB reset, multi-lang, AI/Instant, sync, self-heal."""
    stale_dir = tmp_path / ".magallan"
    stale_dir.mkdir(parents=True)
    (stale_dir / "index.db").write_text("stale leftover db", encoding="utf-8")

    db_path = _reset_magallan_db(tmp_path)
    assert not db_path.exists()

    settings = load_settings({"embedding_dim": 8, "rerank_top_k": 5, "rerank_max_chars": 600})
    parser = TreeSitterCodeParser()
    embedder, reranker = DeterministicRepoEmbedder(), DeterministicCardReranker()

    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec_index,
    ):
        for rel_path, source_text in _build_fixture_repo().items():
            store.upsert_parsed_file(parser.parse_file(rel_path, source_text.encode(), TIME_T1))

        assert db_path.is_file()
        health = store.health()
        assert health.is_healthy is True
        assert health.total_files == 21
        assert health.embedded_symbols == 0
        assert len(store.get_file_edges("src/auth/sessions.py")) >= 2
        auth_skel = store.get_file_skeleton("src/auth/sessions.py")
        assert auth_skel is not None
        assert "..." in auth_skel.skeleton_text

        svc = HybridSearchService(store, vec_index, embedder, reranker, settings)
        ts_hits = svc.search("deduplicate stripe billing webhook", limit=3, use_semantic=False)
        rust_hits = svc.search("rebuild sqlite write ahead log", limit=3, use_semantic=False)
        assert ts_hits[0].symbol.symbol_id == "web/webhook.ts::routePaymentWebhook"
        assert rust_hits[0].symbol.symbol_id == "core/wal.rs::repair_wal_checkpoint"

        unembedded_ids = list(vec_index.list_unembedded_symbol_ids(limit=100))
        ready_symbols = [
            sym
            for sym_id, sym in store.get_symbols_by_ids(unembedded_ids).items()
            if sym_id != "src/auth/sessions.py::revoke_stale_sessions"
        ]
        vec_index.upsert_vectors(embedder.embed_symbols(ready_symbols))
        partial_hits = svc.search("invalidate expired user sessions", limit=5, use_semantic=True)
        assert partial_hits[0].symbol.symbol_id == "src/auth/sessions.py::revoke_stale_sessions"
        assert all(len(cand.text) <= 600 for cand in reranker.shortlists[-1])

        remaining_ids = vec_index.list_unembedded_symbol_ids(limit=100)
        assert remaining_ids == ("src/auth/sessions.py::revoke_stale_sessions",)
        remaining_syms = list(store.get_symbols_by_ids(remaining_ids).values())
        assert len(format_symbol_embedding_text(remaining_syms[0], max_chars=400)) <= 400
        vec_index.upsert_vectors(embedder.embed_symbols(remaining_syms))
        assert vec_index.list_unembedded_symbol_ids(limit=100) == ()

        full_ai_hits = svc.search("revoke_stale_sessions", limit=5, use_semantic=True)
        assert full_ai_hits[0].symbol.symbol_id == "src/auth/sessions.py::revoke_stale_sessions"
        assert full_ai_hits[0].vector_score > 0.9

        _verify_sync_edit_and_delete(parser, store, vec_index)

    _verify_corrupt_recovery(tmp_path, db_path, settings)
