"""Application service orchestrating FTS5, quantized vectors, RRF fusion, and reranking."""

from collections.abc import Sequence

from magallan.config import MagallanSettings, load_settings
from magallan.domain.contracts import (
    RerankCandidate,
    RerankResult,
    SearchHit,
    SymbolChunk,
    VectorSearchHit,
    require_strict_int,
)
from magallan.domain.retrieval import (
    HybridCandidateScore,
    analyze_query_terms,
    apply_partial_index_fairness,
    finalize_hybrid_hits,
    format_symbol_embedding_text,
    fuse_hybrid_candidates,
    validate_rerank_query,
)
from magallan.ports import Embedder, IndexStore, Reranker, VectorIndex

MIN_CANDIDATE_POOL = 40
MAX_CANDIDATE_POOL = 200
FTS_OVERSAMPLE_MULTIPLIER = 3


class HybridSearchService:
    """Coordinate lexical BM25, quantized semantic vectors, RRF, and cross-encoder reranking."""

    def __init__(
        self,
        store: IndexStore,
        vector_index: VectorIndex,
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
        settings: MagallanSettings | None = None,
    ) -> None:
        self._store = store
        self._vector_index = vector_index
        self._embedder = embedder
        self._reranker = reranker
        self._settings = settings or load_settings()

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        use_semantic: bool = True,
        use_rerank: bool = True,
    ) -> tuple[SearchHit, ...]:
        """Run end-to-end hybrid search returning sorted SearchHits with score breakdowns."""
        clean_query = validate_rerank_query(query, max_chars=self._settings.rerank_max_chars)
        checked_limit = require_strict_int(limit, "limit", minimum=1)
        query_terms = analyze_query_terms(clean_query)
        if not query_terms.raw_compounds:
            return ()
        pool_size = min(
            MAX_CANDIDATE_POOL,
            max(
                MIN_CANDIDATE_POOL,
                checked_limit * FTS_OVERSAMPLE_MULTIPLIER,
                self._settings.rerank_top_k * 2,
            ),
        )
        fts_hits = self._store.search_symbols_fts(clean_query, limit=pool_size)
        vector_hits = self._run_semantic_search(clean_query, pool_size, use_semantic=use_semantic)
        if not fts_hits and not vector_hits:
            return ()
        symbols_by_id = self._resolve_symbols_map(
            [hit.symbol for hit in fts_hits],
            [hit.symbol_id for hit in vector_hits],
        )
        if not symbols_by_id:
            return ()
        fused = fuse_hybrid_candidates(
            clean_query,
            fts_hits,
            vector_hits,
            symbols_by_id,
            self._settings.rrf_k,
        )
        has_semantic_vectors = bool(vector_hits)
        if has_semantic_vectors:
            unembedded_ids = self._vector_index.filter_unembedded_ids(list(symbols_by_id))
            fused = apply_partial_index_fairness(
                fused,
                unembedded_ids,
                has_semantic_vectors=True,
            )
        rerank_results = self._run_rerank(clean_query, fused, use_rerank=use_rerank)
        final_hits = finalize_hybrid_hits(
            fused,
            rerank_results,
            query_terms.is_identifier_like,
            has_semantic_vectors=has_semantic_vectors,
        )
        return final_hits[:checked_limit]

    def _run_semantic_search(
        self,
        clean_query: str,
        pool_size: int,
        *,
        use_semantic: bool,
    ) -> tuple[VectorSearchHit, ...]:
        if not use_semantic or self._embedder is None:
            return ()
        if self._vector_index.count_embedded_vectors() == 0:
            return ()
        query_vector = self._embedder.embed_query(clean_query)
        return self._vector_index.search_vectors(query_vector, limit=pool_size)

    def _resolve_symbols_map(
        self,
        fts_symbols: list[SymbolChunk],
        vector_symbol_ids: list[str],
    ) -> dict[str, SymbolChunk]:
        symbols_by_id = {symbol.symbol_id: symbol for symbol in fts_symbols}
        missing_ids = [sym_id for sym_id in vector_symbol_ids if sym_id not in symbols_by_id]
        if missing_ids:
            symbols_by_id.update(self._store.get_symbols_by_ids(missing_ids))
        return symbols_by_id

    def _run_rerank(
        self,
        clean_query: str,
        fused_candidates: Sequence[HybridCandidateScore],
        *,
        use_rerank: bool,
    ) -> tuple[RerankResult, ...]:
        if not use_rerank or self._reranker is None or not fused_candidates:
            return ()
        shortlist = fused_candidates[: self._settings.rerank_top_k]
        rerank_inputs: list[RerankCandidate] = []
        for entry in shortlist:
            card_text = format_symbol_embedding_text(
                entry.symbol,
                max_chars=self._settings.rerank_max_chars,
            )
            rerank_inputs.append(
                RerankCandidate(candidate_id=entry.symbol.symbol_id, text=card_text)
            )
        if not rerank_inputs:
            return ()
        return self._reranker.rerank(
            clean_query,
            rerank_inputs,
            top_k=self._settings.rerank_top_k,
        )
