"""Exhaustive Step 5.2/5.3 tests for fairness, dual-mode blend, and Phase-2 rescue."""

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
    RerankCandidate,
    RerankResult,
    SymbolChunk,
    SymbolKind,
    SymbolVectorInput,
)
from magallan.domain.retrieval import (
    HybridCandidateScore,
    apply_partial_index_fairness,
    finalize_hybrid_hits,
)
from magallan.domain.retrieval.hybrid_ranker import PARTIAL_INDEX_FAIRNESS_FACTOR

TIME_T1 = datetime(2026, 12, 11, 14, 0, 0, tzinfo=UTC)


def _basis_vector(axis: int) -> tuple[float, ...]:
    values = [0.02] * 8
    values[axis] = 1.0
    return tuple(values)


class SessionEmbedder:
    """Deterministic orthogonal embedder separating session revocation vs generic helpers."""

    model_name = "fake/session-embedder"
    embedding_dim = 8

    def __init__(self) -> None:
        self.queries: list[str] = []

    def _encode(self, text: str) -> tuple[float, ...]:
        lowered = text.lower()
        if "revoke" in lowered or "invalidate" in lowered:
            return _basis_vector(0)
        return _basis_vector(1)

    def embed_symbols(self, symbols: Sequence[SymbolChunk]) -> tuple[SymbolVectorInput, ...]:
        return tuple(
            SymbolVectorInput(
                symbol_id=sym.symbol_id,
                values=self._encode(f"{sym.name} {sym.docstring} {sym.body}"),
            )
            for sym in symbols
        )

    def embed_query(self, query: str) -> tuple[float, ...]:
        self.queries.append(query)
        return self._encode(query)

    def is_loaded(self) -> bool:
        return True

    def close(self) -> None:
        return None


class RecordingOverlapReranker:
    """Deterministic cross-encoder double recording shortlist sizes and word overlap."""

    model_name = "fake/tinybert-overlap"
    max_tokens = 192

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[RerankCandidate, ...]]] = []

    def rerank(
        self, query: str, candidates: Sequence[RerankCandidate], top_k: int | None = None
    ) -> tuple[RerankResult, ...]:
        cap = len(candidates) if top_k is None else min(len(candidates), top_k)
        shortlist = tuple(candidates[:cap])
        self.calls.append((query, shortlist))
        words = [token for token in query.lower().split() if len(token) > 2]
        scored = [
            (
                entry.candidate_id,
                min(0.99, 0.1 * sum(1 for token in words if token in entry.text.lower())),
            )
            for entry in shortlist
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


def _make_symbol(file_path: str, name: str, body: str = "def fn(): return 1") -> SymbolChunk:
    return SymbolChunk(
        symbol_id=f"{file_path}::{name}",
        file_path=file_path,
        language="python",
        kind=SymbolKind.FUNCTION,
        name=name,
        qualified_name=name,
        signature=f"def {name}():",
        body=body,
        start_line=1,
        end_line=max(1, len(body.splitlines())),
        content_hash=sha256(f"{file_path}:{name}:{body}".encode()).hexdigest(),
        token_count=8,
    )


def _cand(
    file_path: str,
    name: str,
    *,
    bm25_score: float = 5.0,
    vector_score: float = 0.0,
    rrf_score: float = 1.0 / 61.0,
    factor: float = 1.0,
    has_exact: bool = False,
) -> HybridCandidateScore:
    return HybridCandidateScore(
        symbol=_make_symbol(file_path, name),
        bm25_score=bm25_score,
        vector_score=vector_score,
        rrf_score=rrf_score,
        exact_boost=0.0,
        pre_rerank_score=rrf_score * factor,
        has_exact_symbol_match=has_exact,
    )


def test_partial_index_fairness_guards_structural_factors_and_ordering() -> None:
    """Impute 0.90 RRF for FTS-only unembedded candidates while honoring guards."""
    assert pytest.approx(0.90) == PARTIAL_INDEX_FAIRNESS_FACTOR
    assert apply_partial_index_fairness([], frozenset({"a"})) == ()
    embedded_top = _cand("src/a.py", "alpha", bm25_score=4.0, vector_score=0.9, rrf_score=2 / 65)
    unembedded = _cand(
        "tests/test_b.py",
        "beta",
        bm25_score=6.0,
        vector_score=0.0,
        rrf_score=1 / 61,
        factor=0.85 * 0.95,
    )
    vec_race = _cand("src/c.py", "gamma", bm25_score=5.0, vector_score=0.5, rrf_score=2 / 66)
    zero_rrf = _cand("src/d.py", "delta", bm25_score=0.0, vector_score=0.0, rrf_score=0.0)
    targets = frozenset(
        {unembedded.symbol.symbol_id, vec_race.symbol.symbol_id, zero_rrf.symbol.symbol_id}
    )

    untouched = apply_partial_index_fairness(
        [embedded_top, unembedded], targets, has_semantic_vectors=False
    )
    assert untouched[1].pre_rerank_score == unembedded.pre_rerank_score

    adjusted = apply_partial_index_fairness([embedded_top, unembedded, vec_race, zero_rrf], targets)
    by_id = {entry.symbol.symbol_id: entry for entry in adjusted}
    expected_pre = ((1 / 61) * 1.90) * (0.85 * 0.95)
    assert by_id[unembedded.symbol.symbol_id].pre_rerank_score == pytest.approx(expected_pre)
    assert by_id[unembedded.symbol.symbol_id].rrf_score == pytest.approx(1 / 61)
    assert by_id[vec_race.symbol.symbol_id].pre_rerank_score == vec_race.pre_rerank_score
    assert by_id[zero_rrf.symbol.symbol_id].pre_rerank_score == 0.0
    assert adjusted[0].symbol.symbol_id == embedded_top.symbol.symbol_id


def test_dual_mode_blend_weights_cover_all_four_quadrants_and_guard() -> None:
    """Verify Hybrid-led NL+Vec (0.60/0.40) flips to TinyBERT-led Instant (0.35/0.65)."""
    high_hyb = _cand("src/hi.py", "high_hyb", rrf_score=0.04, factor=1.0, has_exact=True)
    high_rer = _cand("src/re.py", "high_rer", rrf_score=0.02, factor=1.0, has_exact=False)
    hi_id, re_id = high_hyb.symbol.symbol_id, high_rer.symbol.symbol_id
    rerank_pair = (
        RerankResult(candidate_id=re_id, rerank_score=0.95, rank=1),
        RerankResult(candidate_id=hi_id, rerank_score=0.35, rank=2),
    )

    nl_vec = finalize_hybrid_hits(
        [high_hyb, high_rer], rerank_pair, False, has_semantic_vectors=True
    )
    assert [hit.symbol.symbol_id for hit in nl_vec] == [hi_id, re_id]
    assert nl_vec[0].final_score == pytest.approx((0.60 * 1.0) + (0.40 * 0.35) + 0.15)
    assert nl_vec[1].final_score == pytest.approx((0.60 * 0.5) + (0.40 * 0.95))

    plain_hi = high_hyb.model_copy(update={"has_exact_symbol_match": False})
    nl_vec_noguard = finalize_hybrid_hits(
        [plain_hi, high_rer], rerank_pair, False, has_semantic_vectors=True
    )
    assert nl_vec_noguard[0].symbol.symbol_id == hi_id
    nl_instant = finalize_hybrid_hits(
        [plain_hi, high_rer], rerank_pair, False, has_semantic_vectors=False
    )
    assert nl_instant[0].symbol.symbol_id == re_id
    assert nl_instant[0].final_score == pytest.approx((0.35 * 0.5) + (0.65 * 0.95))

    id_vec = finalize_hybrid_hits(
        [high_hyb, high_rer], rerank_pair, True, has_semantic_vectors=True
    )
    id_inst = finalize_hybrid_hits(
        [high_hyb, high_rer], rerank_pair, True, has_semantic_vectors=False
    )
    assert id_vec[0].final_score == pytest.approx((0.70 * 1.0) + (0.30 * 0.35) + 0.15)
    assert id_inst[0].final_score == pytest.approx((0.60 * 1.0) + (0.40 * 0.35) + 0.15)


def test_finalize_hybrid_hits_normalizes_logits_handles_empty_and_tail_ceiling() -> None:
    """Normalize unbounded/flat logits cleanly and cap unreranked tail below reranked."""
    first = _cand("src/one.py", "one", rrf_score=0.05)
    second = _cand("src/two.py", "two", rrf_score=0.04)
    tail = _cand("src/tail.py", "tail", rrf_score=0.03)
    one_id, two_id = first.symbol.symbol_id, second.symbol.symbol_id

    assert finalize_hybrid_hits([], (), False) == ()
    fallback = finalize_hybrid_hits([first, second], (), False)
    assert [hit.rerank_score for hit in fallback] == [None, None]
    assert [hit.final_score for hit in fallback] == [0.05, 0.04]

    logits = (
        RerankResult(candidate_id=two_id, rerank_score=4.5, rank=1),
        RerankResult(candidate_id=one_id, rerank_score=-1.5, rank=2),
    )
    blended = finalize_hybrid_hits([first, second, tail], logits, False, has_semantic_vectors=True)
    assert blended[0].symbol.symbol_id == two_id
    assert blended[0].final_score == pytest.approx((0.60 * 0.8) + (0.40 * 1.0))
    assert blended[-1].symbol.symbol_id == tail.symbol.symbol_id
    assert blended[-1].rerank_score is None
    assert blended[-1].final_score < blended[1].final_score

    flat_logits = (
        RerankResult(candidate_id=one_id, rerank_score=3.0, rank=1),
        RerankResult(candidate_id=two_id, rerank_score=3.0, rank=2),
    )
    flat_hits = finalize_hybrid_hits([first, second], flat_logits, False)
    assert flat_hits[0].final_score == pytest.approx((0.60 * 1.0) + (0.40 * 0.5))


def test_partial_phase2_fairness_rescues_target_at_top5_and_600_chars(tmp_path: Path) -> None:
    """Rescue unembedded target over 25 embedded helpers at rerank_top_k=5 and 600 chars."""
    settings = load_settings({"embedding_dim": 8, "rerank_top_k": 5, "rerank_max_chars": 600})
    embedder, reranker = SessionEmbedder(), RecordingOverlapReranker()
    parser = TreeSitterCodeParser()
    filler = "    step = 1\n" * 180
    files: dict[str, bytes] = {
        f"src/mod_{idx:02d}.py": (
            f"def session_helper_{idx:02d}(user_id: str) -> bool:\n"
            f'    """Validate active session token expiry cache state {idx}."""\n'
            f"    return bool(user_id)\n"
        ).encode()
        for idx in range(25)
    }
    files["src/auth/revocation.py"] = (
        "def revoke_expired_sessions(store, user_id: str) -> int:\n"
        '    """Invalidate expired session tokens across all active devices."""\n'
        f"{filler}    return len(user_id)\n"
    ).encode()
    files["tests/test_revocation.py"] = (
        b"def test_revoke_expired_sessions() -> None:\n"
        b'    """Verify session revocation purges expired tokens."""\n'
        b"    assert True\n"
    )
    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec_index,
    ):
        embedded_symbols: list[SymbolChunk] = []
        for rel_path, source_bytes in files.items():
            parsed = parser.parse_file(rel_path, source_bytes, TIME_T1)
            store.upsert_parsed_file(parsed)
            if rel_path != "src/auth/revocation.py":
                embedded_symbols.extend(parsed.symbols)
        vec_index.upsert_vectors(embedder.embed_symbols(embedded_symbols))

        svc = HybridSearchService(store, vec_index, embedder, reranker, settings)
        hits = svc.search("invalidate expired session tokens", limit=5)
        target_id = "src/auth/revocation.py::revoke_expired_sessions"
        assert hits[0].symbol.symbol_id == target_id
        assert all(len(cand.text) <= 600 for cand in reranker.calls[-1][1])
        assert all(not h.symbol.file_path.startswith("tests/") for h in hits)

        instant_hits = svc.search("invalidate expired session tokens", limit=5, use_semantic=False)
        assert instant_hits[0].symbol.symbol_id == target_id
        assert len(embedder.queries) == 1
