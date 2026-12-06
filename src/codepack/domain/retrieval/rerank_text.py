"""Pure validation, sanitization, deduplication, and ordering helpers for reranking."""

import math
from collections.abc import Mapping, Sequence
from numbers import Real
from typing import Any, cast

from codepack.domain.contracts import RerankCandidate, RerankResult
from codepack.domain.retrieval.embedding_text import sanitize_embedding_text

DEFAULT_RERANK_TEXT_MAX_CHARS = 2000
MIN_RERANK_TEXT_MAX_CHARS = 64


def _validate_positive_bound(raw_limit: int, field_label: str, minimum: int) -> int:
    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
        raise ValueError(f"{field_label} must be an integer.")
    if raw_limit < minimum:
        raise ValueError(f"{field_label} must be >= {minimum}.")
    return raw_limit


def validate_rerank_query(
    query: str,
    max_chars: int = DEFAULT_RERANK_TEXT_MAX_CHARS,
) -> str:
    """Validate, sanitize, and length-bound a cross-encoder rerank query string."""
    bounded_chars = _validate_positive_bound(max_chars, "max_chars", MIN_RERANK_TEXT_MAX_CHARS)
    clean_query = sanitize_embedding_text(query).strip()
    if not clean_query:
        raise ValueError("Rerank query must not be blank.")
    if len(clean_query) <= bounded_chars:
        return clean_query
    bounded_query = clean_query[:bounded_chars].rstrip()
    if not bounded_query:
        raise ValueError("Rerank query must not be blank.")
    return bounded_query


def prepare_rerank_candidates(
    candidates: Sequence[RerankCandidate],
    max_candidates: int,
    max_chars: int = DEFAULT_RERANK_TEXT_MAX_CHARS,
) -> tuple[RerankCandidate, ...]:
    """Deduplicate preserving first occurrence, sanitize, bound text, and cap at max_candidates."""
    bounded_limit = _validate_positive_bound(max_candidates, "max_candidates", 1)
    bounded_chars = _validate_positive_bound(max_chars, "max_chars", MIN_RERANK_TEXT_MAX_CHARS)
    seen_ids: set[str] = set()
    prepared: list[RerankCandidate] = []
    for candidate in candidates:
        if candidate.candidate_id in seen_ids:
            continue
        seen_ids.add(candidate.candidate_id)
        cleaned_text = sanitize_embedding_text(candidate.text).strip()
        if not cleaned_text:
            raise ValueError(f"Rerank candidate {candidate.candidate_id!r} text must not be blank.")
        bounded_text = (
            cleaned_text
            if len(cleaned_text) <= bounded_chars
            else cleaned_text[:bounded_chars].rstrip()
        )
        if not bounded_text:
            raise ValueError(f"Rerank candidate {candidate.candidate_id!r} text must not be blank.")
        prepared.append(RerankCandidate(candidate_id=candidate.candidate_id, text=bounded_text))
        if len(prepared) >= bounded_limit:
            break
    return tuple(prepared)


def _parse_scored_entry(
    raw_candidate_id: object,
    raw_score: object,
    index_by_id: Mapping[str, int],
    seen_ids: set[str],
) -> tuple[str, float]:
    if not isinstance(raw_candidate_id, str) or raw_candidate_id not in index_by_id:
        raise ValueError(f"Reranker returned unknown candidate_id: {raw_candidate_id!r}")
    if raw_candidate_id in seen_ids:
        raise ValueError(f"Reranker returned duplicate candidate_id: {raw_candidate_id!r}")
    if isinstance(raw_score, bool) or not isinstance(raw_score, Real):
        raise ValueError(f"Reranker returned non-numeric score for {raw_candidate_id!r}.")
    numeric_score = float(cast(Any, raw_score))
    if not math.isfinite(numeric_score):
        raise ValueError(f"Reranker returned non-finite score for {raw_candidate_id!r}.")
    seen_ids.add(raw_candidate_id)
    return raw_candidate_id, numeric_score


def build_ranked_results(
    expected_candidate_ids: Sequence[str],
    scored_entries: Sequence[tuple[object, object]],
) -> tuple[RerankResult, ...]:
    """Validate backend scores and sort deterministically descending with 1-based ranks."""
    index_by_id = {
        candidate_id: position for position, candidate_id in enumerate(expected_candidate_ids)
    }
    if len(index_by_id) != len(expected_candidate_ids):
        raise ValueError("expected_candidate_ids must not contain duplicates.")
    seen_ids: set[str] = set()
    validated_pairs = [
        _parse_scored_entry(raw_candidate_id, raw_score, index_by_id, seen_ids)
        for raw_candidate_id, raw_score in scored_entries
    ]
    if len(seen_ids) != len(index_by_id):
        missing_ids = sorted(set(index_by_id) - seen_ids)
        raise ValueError(f"Reranker omitted expected candidate_ids: {missing_ids}")
    validated_pairs.sort(
        key=lambda pair: (-pair[1], index_by_id[pair[0]], pair[0]),
    )
    return tuple(
        RerankResult(
            candidate_id=candidate_id,
            rerank_score=score,
            rank=rank_index,
        )
        for rank_index, (candidate_id, score) in enumerate(validated_pairs, start=1)
    )
