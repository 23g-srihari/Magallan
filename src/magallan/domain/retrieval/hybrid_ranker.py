"""Pure RRF fusion, partial-index fairness, exact boosting, and TinyBERT blending."""

from collections.abc import Mapping, Sequence, Set

from magallan.domain.contracts import (
    FtsSymbolHit,
    MagallanContract,
    RerankResult,
    SearchHit,
    SymbolChunk,
    VectorSearchHit,
)
from magallan.domain.indexing.fts_query import CONVERSATIONAL_STOP_WORDS
from magallan.domain.tokenization import split_identifier, tokenize_code_text
from magallan.domain.tokenization.identifiers import COMPOUND_TOKEN_PATTERN

EXACT_SYMBOL_BONUS = 0.030
SUFFIX_SYMBOL_BONUS = 0.025
QUALIFIED_MATCH_BONUS = 0.015
IDENTIFIER_BODY_BONUS = 0.015
SUBTOKEN_OVERLAP_BONUS = 0.015
TEST_PATH_SCORE_FACTOR = 0.85
PARENT_STUB_SCORE_FACTOR = 0.95
PARTIAL_INDEX_FAIRNESS_FACTOR = 0.90
ID_VECTOR_HYBRID_WEIGHT = 0.70
ID_VECTOR_RERANK_WEIGHT = 0.30
ID_INSTANT_HYBRID_WEIGHT = 0.60
ID_INSTANT_RERANK_WEIGHT = 0.40
NL_VECTOR_HYBRID_WEIGHT = 0.60
NL_VECTOR_RERANK_WEIGHT = 0.40
NL_INSTANT_HYBRID_WEIGHT = 0.35
NL_INSTANT_RERANK_WEIGHT = 0.65
EXACT_BLEND_GUARD_BONUS = 0.15
TAIL_SCORE_CEILING_FACTOR = 0.50
TEST_QUERY_TOKENS = frozenset({"test", "tests", "spec", "specs", "mock", "mocks", "fixture"})
TEST_PATH_MARKERS = ("tests/", "/tests/", "/test/", "__tests__/", "test_", "_test.", ".test.")


class QueryMatchTerms(MagallanContract):
    """Normalized query terms and structural intent signals for exact boosting."""

    raw_compounds: tuple[str, ...]
    split_tokens: tuple[str, ...]
    qualified_token: str
    is_identifier_like: bool
    wants_tests: bool


class HybridCandidateScore(MagallanContract):
    """Intermediate pre-rerank score breakdown produced by RRF and exact matching."""

    symbol: SymbolChunk
    bm25_score: float
    vector_score: float
    rrf_score: float
    exact_boost: float
    pre_rerank_score: float
    has_exact_symbol_match: bool


def analyze_query_terms(raw_query: str) -> QueryMatchTerms:
    """Extract normalized compound terms, split tokens, and identifier intent."""
    compounds: dict[str, None] = {}
    original_tokens: list[str] = []
    for match in COMPOUND_TOKEN_PATTERN.finditer(raw_query):
        raw_token = match.group(0).strip("_")
        if raw_token:
            original_tokens.append(raw_token)
            compounds.setdefault(raw_token.casefold(), None)
    raw_compounds = tuple(compounds.keys())
    meaningful_splits: dict[str, None] = {}
    for token in raw_compounds:
        if token not in CONVERSATIONAL_STOP_WORDS:
            for sub_token in split_identifier(token):
                if sub_token not in CONVERSATIONAL_STOP_WORDS:
                    meaningful_splits.setdefault(sub_token, None)
    split_tokens = tuple(meaningful_splits.keys()) or raw_compounds
    stripped = raw_query.strip()
    is_qualified_expr = (
        bool(stripped)
        and not any(char.isspace() for char in stripped)
        and ("." in stripped or "::" in stripped)
    )
    qualified_token = stripped.replace("::", ".").strip(".").casefold() if is_qualified_expr else ""
    single_token = original_tokens[0] if len(original_tokens) == 1 else ""
    is_identifier_like = is_qualified_expr or (
        bool(single_token)
        and (
            "_" in single_token
            or any(char.isupper() for char in single_token[1:])
            or any(char.isdigit() for char in single_token)
        )
    )
    wants_tests = bool((set(raw_compounds) | set(split_tokens)) & TEST_QUERY_TOKENS)
    return QueryMatchTerms(
        raw_compounds=raw_compounds,
        split_tokens=split_tokens,
        qualified_token=qualified_token,
        is_identifier_like=is_identifier_like,
        wants_tests=wants_tests,
    )


def _is_test_file_path(file_path: str) -> bool:
    lowered = file_path.casefold()
    basename = lowered.rsplit("/", maxsplit=1)[-1]
    return (
        any(marker in lowered for marker in TEST_PATH_MARKERS)
        or basename.startswith("test_")
        or ".spec." in basename
    )


def _compute_symbol_boost(
    symbol: SymbolChunk,
    query_terms: QueryMatchTerms,
) -> tuple[float, bool, float]:
    base_name = symbol.name.casefold().split("#part_", maxsplit=1)[0]
    base_qname = symbol.qualified_name.casefold().split("#part_", maxsplit=1)[0]
    raw_set = set(query_terms.raw_compounds)
    exact_hit = base_name in raw_set or base_qname in raw_set
    boost = EXACT_SYMBOL_BONUS if exact_hit else 0.0
    if not exact_hit and any(base_qname.endswith(f".{term}") for term in raw_set):
        exact_hit = True
        boost += SUFFIX_SYMBOL_BONUS
    if query_terms.qualified_token and (
        base_qname == query_terms.qualified_token
        or base_qname.endswith(f".{query_terms.qualified_token}")
    ):
        exact_hit = True
        boost += QUALIFIED_MATCH_BONUS
    if query_terms.is_identifier_like and query_terms.raw_compounds:
        primary = query_terms.qualified_token or query_terms.raw_compounds[0]
        if primary in symbol.body.casefold():
            exact_hit = True
            boost += IDENTIFIER_BODY_BONUS
    if query_terms.split_tokens:
        symbol_tokens = set(tokenize_code_text(f"{base_qname} {symbol.file_path}"))
        overlap = len(symbol_tokens & set(query_terms.split_tokens))
        boost += SUBTOKEN_OVERLAP_BONUS * (overlap / len(query_terms.split_tokens))
    factor = 1.0
    if _is_test_file_path(symbol.file_path) and not query_terms.wants_tests:
        factor *= TEST_PATH_SCORE_FACTOR
    if symbol.part_index is None and symbol.part_count is not None:
        factor *= PARENT_STUB_SCORE_FACTOR
    return boost, exact_hit, factor


def _candidate_sort_key(cand: HybridCandidateScore) -> tuple[float, int, float, float, float, str]:
    return (
        -cand.pre_rerank_score,
        -int(cand.has_exact_symbol_match),
        -cand.rrf_score,
        -cand.bm25_score,
        -cand.vector_score,
        cand.symbol.symbol_id,
    )


def fuse_hybrid_candidates(
    raw_query: str,
    fts_hits: Sequence[FtsSymbolHit],
    vector_hits: Sequence[VectorSearchHit],
    symbols_by_id: Mapping[str, SymbolChunk],
    rrf_k: int,
) -> tuple[HybridCandidateScore, ...]:
    """Fuse lexical BM25 and quantized semantic rankings via RRF and exact boosts."""
    query_terms = analyze_query_terms(raw_query)
    fts_ranks: dict[str, tuple[int, float]] = {}
    for rank_idx, fts_hit in enumerate(fts_hits, start=1):
        sym_id = fts_hit.symbol.symbol_id
        if sym_id not in fts_ranks:
            fts_ranks[sym_id] = (rank_idx, fts_hit.bm25_score)
    vec_ranks: dict[str, tuple[int, float]] = {}
    for rank_idx, vec_hit in enumerate(vector_hits, start=1):
        if vec_hit.symbol_id not in vec_ranks:
            vec_ranks[vec_hit.symbol_id] = (rank_idx, vec_hit.cosine_similarity)
    all_ids = dict.fromkeys((*fts_ranks.keys(), *vec_ranks.keys()))
    candidates: list[HybridCandidateScore] = []
    for sym_id in all_ids:
        symbol = symbols_by_id.get(sym_id)
        if symbol is None:
            continue
        fts_entry = fts_ranks.get(sym_id)
        vec_entry = vec_ranks.get(sym_id)
        bm25_score = fts_entry[1] if fts_entry is not None else 0.0
        vector_score = vec_entry[1] if vec_entry is not None else 0.0
        rrf_score = (1.0 / (rrf_k + fts_entry[0]) if fts_entry is not None else 0.0) + (
            1.0 / (rrf_k + vec_entry[0]) if vec_entry is not None else 0.0
        )
        exact_boost, exact_hit, factor = _compute_symbol_boost(symbol, query_terms)
        pre_rerank = (rrf_score + exact_boost) * factor
        candidates.append(
            HybridCandidateScore(
                symbol=symbol,
                bm25_score=bm25_score,
                vector_score=vector_score,
                rrf_score=rrf_score,
                exact_boost=exact_boost,
                pre_rerank_score=pre_rerank,
                has_exact_symbol_match=exact_hit,
            )
        )
    candidates.sort(key=_candidate_sort_key)
    return tuple(candidates)


def apply_partial_index_fairness(
    candidates: Sequence[HybridCandidateScore],
    unembedded_ids: Set[str],
    *,
    has_semantic_vectors: bool = True,
) -> tuple[HybridCandidateScore, ...]:
    """Impute missing vector credit for FTS hits still awaiting Phase-2 embedding."""
    if not candidates or not has_semantic_vectors or not unembedded_ids:
        return tuple(candidates)
    adjusted: list[HybridCandidateScore] = []
    changed = False
    for cand in candidates:
        if (
            cand.symbol.symbol_id in unembedded_ids
            and cand.bm25_score > 0.0
            and cand.vector_score == 0.0
        ):
            base_score = cand.rrf_score + cand.exact_boost
            factor = (cand.pre_rerank_score / base_score) if base_score > 0.0 else 1.0
            fair_rrf = cand.rrf_score * (1.0 + PARTIAL_INDEX_FAIRNESS_FACTOR)
            fair_pre = (fair_rrf + cand.exact_boost) * factor
            adjusted.append(cand.model_copy(update={"pre_rerank_score": fair_pre}))
            changed = True
        else:
            adjusted.append(cand)
    if not changed:
        return tuple(candidates)
    adjusted.sort(key=_candidate_sort_key)
    return tuple(adjusted)


def _normalize_rerank_map(rerank_results: Sequence[RerankResult]) -> dict[str, tuple[float, float]]:
    raw_scores = [entry.rerank_score for entry in rerank_results]
    if all(0.0 <= score <= 1.0 for score in raw_scores):
        return {
            entry.candidate_id: (entry.rerank_score, entry.rerank_score) for entry in rerank_results
        }
    min_score = min(raw_scores)
    span = max(raw_scores) - min_score
    if span <= 0.0:
        return {entry.candidate_id: (entry.rerank_score, 0.5) for entry in rerank_results}
    return {
        entry.candidate_id: (entry.rerank_score, (entry.rerank_score - min_score) / span)
        for entry in rerank_results
    }


def _resolve_blend_weights(
    is_identifier_query: bool,
    has_semantic_vectors: bool,
) -> tuple[float, float]:
    if is_identifier_query:
        if has_semantic_vectors:
            return ID_VECTOR_HYBRID_WEIGHT, ID_VECTOR_RERANK_WEIGHT
        return ID_INSTANT_HYBRID_WEIGHT, ID_INSTANT_RERANK_WEIGHT
    if has_semantic_vectors:
        return NL_VECTOR_HYBRID_WEIGHT, NL_VECTOR_RERANK_WEIGHT
    return NL_INSTANT_HYBRID_WEIGHT, NL_INSTANT_RERANK_WEIGHT


def finalize_hybrid_hits(
    fused_candidates: Sequence[HybridCandidateScore],
    rerank_results: Sequence[RerankResult],
    is_identifier_query: bool,
    *,
    has_semantic_vectors: bool = True,
) -> tuple[SearchHit, ...]:
    """Blend pre-rerank RRF scores with cross-encoder scores into final SearchHits."""
    if not fused_candidates:
        return ()
    if not rerank_results:
        return tuple(
            SearchHit(
                symbol=cand.symbol,
                bm25_score=cand.bm25_score,
                vector_score=cand.vector_score,
                rrf_score=cand.rrf_score,
                rerank_score=None,
                final_score=cand.pre_rerank_score,
            )
            for cand in fused_candidates
        )
    rerank_map = _normalize_rerank_map(rerank_results)
    max_pre = max(cand.pre_rerank_score for cand in fused_candidates) or 1.0
    hybrid_w, rerank_w = _resolve_blend_weights(is_identifier_query, has_semantic_vectors)
    scored_rows: list[tuple[int, SearchHit]] = []
    min_reranked_score: float | None = None
    for prior_idx, cand in enumerate(fused_candidates):
        rerank_pair = rerank_map.get(cand.symbol.symbol_id)
        if rerank_pair is None:
            continue
        raw_rerank, norm_rerank = rerank_pair
        norm_hybrid = cand.pre_rerank_score / max_pre
        guard = EXACT_BLEND_GUARD_BONUS if cand.has_exact_symbol_match else 0.0
        blended = (hybrid_w * norm_hybrid) + (rerank_w * norm_rerank) + guard
        min_reranked_score = (
            blended if min_reranked_score is None else min(min_reranked_score, blended)
        )
        scored_rows.append(
            (
                prior_idx,
                SearchHit(
                    symbol=cand.symbol,
                    bm25_score=cand.bm25_score,
                    vector_score=cand.vector_score,
                    rrf_score=cand.rrf_score,
                    rerank_score=raw_rerank,
                    final_score=blended,
                ),
            )
        )
    tail_anchor = min_reranked_score if min_reranked_score is not None else 1.0
    tail_ceiling = tail_anchor * TAIL_SCORE_CEILING_FACTOR
    for prior_idx, cand in enumerate(fused_candidates):
        if cand.symbol.symbol_id in rerank_map:
            continue
        tail_score = (cand.pre_rerank_score / max_pre) * tail_ceiling
        scored_rows.append(
            (
                prior_idx,
                SearchHit(
                    symbol=cand.symbol,
                    bm25_score=cand.bm25_score,
                    vector_score=cand.vector_score,
                    rrf_score=cand.rrf_score,
                    rerank_score=None,
                    final_score=tail_score,
                ),
            )
        )
    scored_rows.sort(
        key=lambda pair: (-pair[1].final_score, pair[0], pair[1].symbol.symbol_id),
    )
    return tuple(hit for _, hit in scored_rows)
