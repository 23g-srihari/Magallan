"""Crowded 2,206-symbol lookalike and large partial-index retrieval tests."""

import time
from collections.abc import Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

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
from magallan.domain.retrieval import HybridCandidateScore, apply_partial_index_fairness

TIME_T1 = datetime(2026, 12, 11, 14, 0, 0, tzinfo=UTC)

DOMAIN_FAMILIES: tuple[tuple[str, str, str, str], ...] = (
    ("webhook", "billing webhook event", "stripe", "event_id"),
    ("hmac", "cryptographic hmac signing", "vault", "grace_seconds"),
    ("lru", "cache lru expiration", "cache_map", "ttl_ms"),
    ("wal", "sqlite write ahead log", "db_path", "frame_id"),
    ("quota", "api rate limiter token", "client_ip", "burst_ms"),
    ("jwt", "bearer eddsa signature claim", "token", "audience"),
)

BOOST_MARKERS = ("dedup", "rotat", "evict", "recover", "refill", "eddsa")

CROWDED_NEEDLES: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "src/payments/stripe_webhook.py",
        "handle_idempotent_stripe_webhook(event_id: str, payload: bytes) -> bool",
        "Deduplicate incoming Stripe billing webhooks via event idempotency keys.",
        "return mark_event_processed(event_id, payload)",
        "deduplicate stripe billing webhook events with idempotency key",
    ),
    (
        "src/security/hmac_rotation.py",
        "rotate_hmac_signing_keys(vault, grace_seconds: int) -> str",
        "Promote secondary HMAC secret key while old keys stay valid in grace.",
        "return vault.roll_key(grace_seconds)",
        "rotate cryptographic hmac secret signing keys with grace period",
    ),
    (
        "src/cache/lru_eviction.py",
        "evict_expired_lru_entries(cache_map: dict, now_ts: int) -> int",
        "Scan least recently used cache slots and purge entries past TTL deadline.",
        "return purge_stale(cache_map, now_ts)",
        "purge stale cache entries past ttl deadline from lru map",
    ),
    (
        "src/storage/wal_repair.py",
        "recover_corrupt_wal_header(db_path: str) -> bool",
        "Rebuild damaged SQLite write ahead log frame header preserving vectors.",
        "return repair_wal_frames(db_path)",
        "repair damaged sqlite write ahead log header preserving vectors",
    ),
    (
        "src/ratelimit/token_bucket.py",
        "refill_token_bucket_quota(client_ip: str, elapsed_ms: int) -> float",
        "Replenish per client API rate limiter burst tokens from elapsed ms.",
        "return clamp_burst(client_ip, elapsed_ms)",
        "replenish api rate limiter burst tokens from elapsed time",
    ),
    (
        "src/auth/jwt_guard.py",
        "verify_eddsa_bearer_claim(token: str, public_key: bytes) -> dict",
        "Validate EdDSA JWT signature, audience, and expiration claim strictly.",
        "return decode_eddsa(token, public_key)",
        "validate eddsa jwt signature and expiration claim",
    ),
)


class FamilyEmbedder:
    """Orthogonal 8-dim embedder clustering domain lookalikes cleanly."""

    model_name = "fake/family-embedder"
    embedding_dim = 8

    def _encode(self, text: str) -> tuple[float, ...]:
        lowered = text.lower()
        for idx, (prefix, doc_phrase, arg1, arg2) in enumerate(DOMAIN_FAMILIES):
            key_terms = (prefix, *doc_phrase.split(), arg1, arg2)
            if any(term in lowered for term in key_terms):
                extra = 0.25 if any(m in lowered for m in BOOST_MARKERS) else 0.0
                values = [0.02] * 8
                values[idx] = 1.0 + extra
                return tuple(values)
        return (0.02,) * 7 + (1.0,)

    def embed_symbols(self, symbols: Sequence[SymbolChunk]) -> tuple[SymbolVectorInput, ...]:
        return tuple(
            SymbolVectorInput(
                symbol_id=sym.symbol_id,
                values=self._encode(f"{sym.name} {sym.docstring} {sym.body}"),
            )
            for sym in symbols
        )

    def embed_query(self, query: str) -> tuple[float, ...]:
        return self._encode(query)

    def is_loaded(self) -> bool:
        return True

    def close(self) -> None:
        return None


class CrowdOverlapReranker:
    """Deterministic cross-encoder double penalizing generic lookalike variants."""

    model_name = "fake/tinybert-crowd"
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
        scored = []
        for entry in shortlist:
            lowered = entry.text.lower()
            hits = sum(1 for token in words if token in lowered)
            bonus = 0.05 if "variant" not in lowered else 0.0
            scored.append((entry.candidate_id, min(0.99, 0.1 * hits + bonus)))
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        return tuple(
            RerankResult(candidate_id=cid, rerank_score=score, rank=idx)
            for idx, (cid, score) in enumerate(scored, start=1)
        )

    def is_loaded(self) -> bool:
        return True

    def close(self) -> None:
        return None


def test_2206_crowded_lookalikes_hit_100_recall_at_5_under_250ms(tmp_path: Path) -> None:
    """Achieve 100% Recall@1/5 across 2,206 crowded lookalikes in Instant and AI modes."""
    settings = load_settings({"embedding_dim": 8})
    embedder, reranker = FamilyEmbedder(), CrowdOverlapReranker()
    parser = TreeSitterCodeParser()
    all_symbols: list[SymbolChunk] = []
    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec_index,
    ):
        for fi in range(110):
            lines = []
            for k in range(20):
                idx = fi * 20 + k
                prefix, doc_phrase, arg1, arg2 = DOMAIN_FAMILIES[idx % len(DOMAIN_FAMILIES)]
                lines.append(
                    f"def handle_{prefix}_variant_{idx:04d}({arg1}: str, {arg2}: int) -> bool:\n"
                    f'    """Process {doc_phrase} fallback variant {idx}."""\n'
                    f"    return bool({arg1}) and {arg2} >= {idx % 5}\n"
                )
            src_bytes = "\n".join(lines).encode()
            parsed = parser.parse_file(f"src/crowd/f_{fi:03d}.py", src_bytes, TIME_T1)
            store.upsert_parsed_file(parsed)
            all_symbols.extend(parsed.symbols)
        for rel_path, sig, doc_text, ret_line, _ in CROWDED_NEEDLES:
            source = f'def {sig}:\n    """{doc_text}"""\n    {ret_line}\n'
            parsed = parser.parse_file(rel_path, source.encode(), TIME_T1)
            store.upsert_parsed_file(parsed)
            all_symbols.extend(parsed.symbols)
        vec_index.upsert_vectors(embedder.embed_symbols(all_symbols))
        assert vec_index.count_embedded_vectors() >= 2206

        svc = HybridSearchService(store, vec_index, embedder, reranker, settings)
        for use_semantic in (True, False):
            for rel_path, sig, _, _, nl_query in CROWDED_NEEDLES:
                fn_name = sig.split("(", maxsplit=1)[0]
                target_id = f"{rel_path}::{fn_name}"
                t0 = time.perf_counter()
                nl_hits = svc.search(nl_query, limit=5, use_semantic=use_semantic)
                id_hits = svc.search(fn_name, limit=5, use_semantic=use_semantic)
                assert (time.perf_counter() - t0) * 1000.0 < 250.0
                assert nl_hits[0].symbol.symbol_id == target_id
                assert id_hits[0].symbol.symbol_id == target_id
        assert len(reranker.calls[-1][1]) <= 15


def test_large_crowd_fairness_keeps_consensus_ahead_and_top_fts_in_top_5() -> None:
    """Hold embedded consensus Rank 1 while promoting unembedded FTS #1 inside shortlist."""

    def _candidate(sym_id: str, rrf: float, *, vec: float = 0.5) -> HybridCandidateScore:
        path, name = sym_id.split("::")
        symbol = SymbolChunk(
            symbol_id=sym_id,
            file_path=path,
            language="python",
            kind=SymbolKind.FUNCTION,
            name=name,
            qualified_name=name,
            signature=f"def {name}():",
            body="def fn(): return 1",
            start_line=1,
            end_line=1,
            content_hash=sha256(sym_id.encode()).hexdigest(),
            token_count=4,
        )
        return HybridCandidateScore(
            symbol=symbol,
            bm25_score=5.0,
            vector_score=vec,
            rrf_score=rrf,
            exact_boost=0.0,
            pre_rerank_score=rrf,
            has_exact_symbol_match=False,
        )

    consensus = _candidate("src/consensus.py::winner", (1 / 61) + (1 / 62))
    decoys = [
        _candidate(f"src/d_{i:02d}.py::h_{i:02d}", (1 / (65 + i)) + (1 / (68 + i)))
        for i in range(40)
    ]
    unembedded = _candidate("src/fresh.py::pending", 1 / 61, vec=0.0)
    ranked = apply_partial_index_fairness(
        [consensus, *decoys, unembedded], frozenset({unembedded.symbol.symbol_id})
    )
    ranked_ids = [entry.symbol.symbol_id for entry in ranked]
    assert ranked_ids[0] == "src/consensus.py::winner"
    assert ranked_ids.index("src/fresh.py::pending") <= 4
