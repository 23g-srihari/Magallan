"""Exhaustive unit, boundary, edge-case, and integration tests for Step 5.3 hybrid search."""

from collections.abc import Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest

from magallan.adapters.parsing.tree_sitter_parser import TreeSitterCodeParser
from magallan.adapters.storage import SqliteIndexStore, SqliteVectorIndex
from magallan.app import HybridSearchService
from magallan.config import load_settings
from magallan.domain.contracts import (
    FileSkeleton,
    FtsSymbolHit,
    ParsedFile,
    RerankCandidate,
    RerankResult,
    SearchHit,
    SymbolChunk,
    SymbolKind,
    SymbolVectorInput,
    VectorSearchHit,
)
from magallan.domain.retrieval import (
    analyze_query_terms,
    finalize_hybrid_hits,
    fuse_hybrid_candidates,
)

TIME_T1 = datetime(2026, 12, 6, 19, 0, 0, tzinfo=UTC)


class FakeEmbedder:
    """Deterministic fake Embedder tracking query_embed calls."""

    def __init__(self, query_vec: tuple[float, ...] = (1.0, *([0.0] * 7))) -> None:
        self.model_name, self.embedding_dim, self.query_vec = (
            "fake/embedder",
            len(query_vec),
            query_vec,
        )
        self.queries: list[str] = []

    def embed_symbols(self, symbols: Sequence[SymbolChunk]) -> tuple[SymbolVectorInput, ...]:
        return tuple(
            SymbolVectorInput(symbol_id=s.symbol_id, values=self.query_vec) for s in symbols
        )

    def embed_query(self, query: str) -> tuple[float, ...]:
        self.queries.append(query)
        return self.query_vec

    def is_loaded(self) -> bool:
        return True

    def close(self) -> None:
        return None


class FakeReranker:
    """Deterministic fake Reranker returning configured scores per candidate_id."""

    def __init__(self, scores_by_id: dict[str, float] | None = None) -> None:
        self.model_name, self.max_tokens = "fake/reranker", 128
        self.scores_by_id = scores_by_id or {}
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def rerank(
        self, query: str, candidates: Sequence[RerankCandidate], top_k: int | None = None
    ) -> tuple[RerankResult, ...]:
        cap = len(candidates) if top_k is None else min(len(candidates), top_k)
        shortlist = list(candidates[:cap])
        self.calls.append((query, tuple(entry.candidate_id for entry in shortlist)))
        scored = [(e.candidate_id, self.scores_by_id.get(e.candidate_id, 0.1)) for e in shortlist]
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        return tuple(
            RerankResult(candidate_id=cid, rerank_score=score, rank=idx)
            for idx, (cid, score) in enumerate(scored, start=1)
        )

    def is_loaded(self) -> bool:
        return True

    def close(self) -> None:
        return None


def _symbol(
    file_path: str,
    name: str,
    *,
    qname: str | None = None,
    body: str = "def fn():\n    return 1",
    kind: SymbolKind = SymbolKind.FUNCTION,
    part_index: int | None = None,
    part_count: int | None = None,
) -> SymbolChunk:
    resolved = qname or name
    digest = sha256(f"{file_path}:{resolved}:{body}".encode()).hexdigest()
    return SymbolChunk(
        symbol_id=f"{file_path}::{resolved}",
        file_path=file_path,
        language="python",
        kind=kind,
        name=name,
        qualified_name=resolved,
        signature=f"def {name}():",
        body=body,
        start_line=1,
        end_line=max(1, len(body.splitlines())),
        content_hash=digest,
        token_count=8,
        part_index=part_index,
        part_count=part_count,
        is_partial=part_index is not None,
    )


def _parsed_file(file_path: str, symbols: Sequence[SymbolChunk]) -> ParsedFile:
    skel = FileSkeleton(
        file_path=file_path,
        language="python",
        file_hash="0" * 64,
        skeleton_text="...",
        token_count=4,
        line_count=10,
        indexed_at=TIME_T1,
    )
    return ParsedFile(file_skeleton=skel, symbols=tuple(symbols), edges=())


def _rr(symbol: SymbolChunk, score: float, rank: int) -> RerankResult:
    return RerankResult(candidate_id=symbol.symbol_id, rerank_score=score, rank=rank)


def test_sqlite_batch_lookup_dedupes_skips_missing_and_chunks_above_400(tmp_path: Path) -> None:
    """Verify get_symbols_by_ids chunks >400 IDs, deduplicates inputs, and skips stale IDs."""
    symbols = [
        _symbol("src/many.py", f"fn_{i:03d}", body=f"def fn_{i:03d}(): return {i}")
        for i in range(450)
    ]
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        assert store.get_symbols_by_ids([]) == {}
        assert store.get_symbols_by_ids(["   ", ""]) == {}
        store.upsert_parsed_file(_parsed_file("src/many.py", symbols))
        q_ids = [s.symbol_id for s in symbols] + [symbols[0].symbol_id, "src/deleted.py::gone"]
        fetched = store.get_symbols_by_ids(q_ids)
        assert len(fetched) == 450
        assert "src/deleted.py::gone" not in fetched
        assert fetched["src/many.py::fn_449"].name == "fn_449"


def test_query_analysis_qualified_identifiers_and_exact_boost_ties() -> None:
    """Verify identifier detection, dotted/camelCase handling, and exact boost precedence."""
    identifiers = (
        "META_EMBEDDING_MODEL_KEY",
        "HTTP_502_BAD_GATEWAY",
        "verifyBearerJwt",
        "Service.verify_jwt",
        "Auth::verify_jwt",
    )
    assert all(analyze_query_terms(ident).is_identifier_like for ident in identifiers)
    assert analyze_query_terms("how does jwt verification work").is_identifier_like is False
    assert analyze_query_terms("find tests for auth").wants_tests is True

    svc = _symbol("src/auth.py", "verify_jwt", qname="Service.verify_jwt")
    other = _symbol("src/other.py", "verify_jwt", qname="OtherService.verify_jwt")
    fused = fuse_hybrid_candidates(
        "Service.verify_jwt",
        [FtsSymbolHit(symbol=other, bm25_score=5.0), FtsSymbolHit(symbol=svc, bm25_score=5.0)],
        [],
        {other.symbol_id: other, svc.symbol_id: svc},
        rrf_k=60,
    )
    assert [entry.symbol.symbol_id for entry in fused] == [svc.symbol_id, other.symbol_id]


def test_rrf_overlap_stale_vector_skip_and_exact_identifier_protection() -> None:
    """Protect exact symbols over prose decoys while fusing FTS, vectors, and skipping stale IDs."""
    exact = _symbol(
        "src/schema.py",
        "META_EMBEDDING_MODEL_KEY",
        kind=SymbolKind.VARIABLE,
        body='META_EMBEDDING_MODEL_KEY = "embedding_model"',
    )
    decoy = _symbol("src/notes.py", "describe_meta_key", body="Embedding model metadata helper.")
    vec_only = _symbol("src/extra.py", "read_model_meta", body="def read_model_meta(): return None")
    vec_hits = [
        VectorSearchHit(symbol_id=vec_only.symbol_id, cosine_similarity=0.92, hamming_distance=1),
        VectorSearchHit(symbol_id="src/ghost.py::gone", cosine_similarity=0.99, hamming_distance=0),
    ]
    fused = fuse_hybrid_candidates(
        "META_EMBEDDING_MODEL_KEY",
        [FtsSymbolHit(symbol=decoy, bm25_score=9.0), FtsSymbolHit(symbol=exact, bm25_score=6.0)],
        vec_hits,
        {sym.symbol_id: sym for sym in (exact, decoy, vec_only)},
        rrf_k=60,
    )
    assert "src/ghost.py::gone" not in {cand.symbol.symbol_id for cand in fused}
    assert fused[0].symbol.symbol_id == exact.symbol_id
    assert fuse_hybrid_candidates("ghost", [], vec_hits[1:], {}, rrf_k=60) == ()

    final_hits = finalize_hybrid_hits(fused, (_rr(decoy, 0.99, 1), _rr(exact, 0.05, 2)), True)
    assert final_hits[0].symbol.symbol_id == exact.symbol_id
    assert final_hits[0].final_score > final_hits[1].final_score
    assert final_hits[-1].rerank_score is None
    assert final_hits[-1].final_score < final_hits[1].final_score


def test_nl_rerank_logit_normalization_zero_span_and_structural_penalties() -> None:
    """Verify negative logit normalization, zero-span ties, test paths, and #part stubs."""
    body_text = "def parse_all(): pass"
    stub = _symbol("src/big.py", "parse_all", body=body_text, part_index=None, part_count=3)
    part = _symbol(
        "src/big.py",
        "parse_all",
        qname="parse_all#part_2",
        body=body_text,
        part_index=2,
        part_count=3,
    )
    test_sym = _symbol("tests/test_big.py", "parse_all", body=body_text)

    prod_fused = fuse_hybrid_candidates(
        "parse_all",
        [FtsSymbolHit(symbol=s, bm25_score=5.0) for s in (test_sym, stub, part)],
        [],
        {sym.symbol_id: sym for sym in (stub, part, test_sym)},
        rrf_k=60,
    )
    assert [c.symbol.symbol_id for c in prod_fused] == [
        part.symbol_id,
        stub.symbol_id,
        test_sym.symbol_id,
    ]

    test_fused = fuse_hybrid_candidates(
        "test parse_all",
        [FtsSymbolHit(symbol=s, bm25_score=5.0) for s in (stub, test_sym)],
        [],
        {stub.symbol_id: stub, test_sym.symbol_id: test_sym},
        rrf_k=60,
    )
    assert test_fused[0].symbol.symbol_id == test_sym.symbol_id

    neg_logits = finalize_hybrid_hits(
        prod_fused, (_rr(test_sym, -1.0, 1), _rr(stub, -6.0, 2)), False
    )
    assert neg_logits[0].symbol.symbol_id == test_sym.symbol_id
    assert neg_logits[0].rerank_score == -1.0
    assert neg_logits[-1].final_score < neg_logits[1].final_score

    equal_logits = finalize_hybrid_hits(
        test_fused, (_rr(stub, 3.5, 1), _rr(test_sym, 3.5, 2)), False
    )
    assert [h.symbol.symbol_id for h in equal_logits] == [test_sym.symbol_id, stub.symbol_id]


def test_phase1_empty_partial_phase2_punctuation_and_flag_boundaries(tmp_path: Path) -> None:
    """Cover empty DB, Phase-1 FTS-only (0 embed calls), partial vectors, tail cap, and errors."""
    settings = load_settings({"embedding_dim": 8, "rerank_top_k": 2})
    embedder, reranker = FakeEmbedder(), FakeReranker({"src/new.py::verify_bearer_jwt": 0.95})

    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec_index,
    ):
        svc = HybridSearchService(store, vec_index, embedder, reranker, settings)
        assert svc.search("verify jwt") == ()
        assert (embedder.queries, reranker.calls) == ([], [])

        old = _symbol(
            "src/old.py", "decode_jwt_unverified", body="def decode_jwt_unverified(t): return 0"
        )
        new = _symbol(
            "src/new.py", "verify_bearer_jwt", body="def verify_bearer_jwt(t): return True"
        )
        third = _symbol("src/third.py", "refresh_jwt", body="def refresh_jwt(t): return t")
        for sym in (old, new, third):
            store.upsert_parsed_file(_parsed_file(sym.file_path, [sym]))

        p1 = svc.search("how verify bearer jwt", limit=5)
        assert embedder.queries == []
        assert (len(reranker.calls), len(reranker.calls[0][1])) == (1, 2)
        assert p1[0].symbol.symbol_id == new.symbol_id
        assert p1[-1].rerank_score is None
        assert p1[-1].final_score < p1[1].final_score

        vec_index.upsert_vectors(
            [SymbolVectorInput(symbol_id=old.symbol_id, values=embedder.query_vec)]
        )
        assert svc.search("??? !!!") == ()
        assert embedder.queries == []
        p2 = svc.search("jwt", limit=5, use_semantic=True, use_rerank=False)
        assert embedder.queries == ["jwt"]
        assert len(p2) == 3
        assert all(hit.rerank_score is None for hit in p2)
        assert (
            svc.search("verify_bearer_jwt", use_semantic=False)[0].symbol.symbol_id == new.symbol_id
        )
        assert len(embedder.queries) == 1

        with pytest.raises(ValueError, match="blank"):
            svc.search("   \x00  ")
        for bad_limit in (0, True):
            with pytest.raises(ValueError, match="limit"):
                svc.search("jwt", limit=bad_limit)


def test_end_to_end_real_parser_sqlite_vector_and_hybrid_search(tmp_path: Path) -> None:
    """Verify full TreeSitter, SQLite FTS, sqlite-vec, and HybridSearchService roundtrip."""
    settings = load_settings({"embedding_dim": 8, "rerank_top_k": 5})
    auth_src = (
        b"def decode_jwt_unverified(t):\n    return t\n\n"
        b"def verify_bearer_jwt(t):\n    return True\n"
    )
    cfg_src = b'META_EMBEDDING_MODEL_KEY = "embedding_model"\nHTTP_502_BAD_GATEWAY = 502\n'
    vec_auth, vec_cfg = (0.98, 0.1, *([0.0] * 6)), (0.1, 0.98, *([0.0] * 6))
    reranker = FakeReranker(
        {
            "src/auth.py::verify_bearer_jwt": 0.94,
            "src/auth.py::decode_jwt_unverified": 0.25,
            "src/cfg.py::META_EMBEDDING_MODEL_KEY": 0.04,
        }
    )
    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec_index,
    ):
        parser = TreeSitterCodeParser()
        store.upsert_parsed_file(parser.parse_file("src/auth.py", auth_src, TIME_T1))
        store.upsert_parsed_file(parser.parse_file("src/cfg.py", cfg_src, TIME_T1))
        vec_index.upsert_vectors(
            [
                SymbolVectorInput(symbol_id="src/auth.py::verify_bearer_jwt", values=vec_auth),
                SymbolVectorInput(symbol_id="src/auth.py::decode_jwt_unverified", values=vec_cfg),
                SymbolVectorInput(symbol_id="src/cfg.py::META_EMBEDDING_MODEL_KEY", values=vec_cfg),
            ]
        )
        svc = HybridSearchService(store, vec_index, FakeEmbedder(vec_auth), reranker, settings)
        nl_hits: tuple[SearchHit, ...] = svc.search("how to verify jwt signature", limit=5)
        assert nl_hits[0].symbol.symbol_id == "src/auth.py::verify_bearer_jwt"
        assert [h.final_score for h in nl_hits] == sorted(
            (h.final_score for h in nl_hits), reverse=True
        )
        id_hits = svc.search("META_EMBEDDING_MODEL_KEY", limit=5)
        assert id_hits[0].symbol.symbol_id == "src/cfg.py::META_EMBEDDING_MODEL_KEY"
        assert id_hits[0].bm25_score > 0.0
