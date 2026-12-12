"""Pure greedy token-budget packer with dynamic reservation and span deduplication."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from magallan.domain.contracts import (
    DependencyEdge,
    FileSkeleton,
    PackedContext,
    SymbolChunk,
)
from magallan.domain.contracts.base import require_non_blank
from magallan.domain.packing.contracts import PackBudgetConfig, PackContextData
from magallan.domain.packing.renderers import (
    format_edge_line,
    format_skeleton_block,
    format_symbol_block,
    render_packed_context,
    render_packed_header,
)
from magallan.domain.packing.selection import (
    collect_candidate_skeletons,
    collect_ranked_edges,
    compute_naive_baseline,
    dedupe_ranked_symbols,
    overlaps_span,
)
from magallan.domain.tokenization import FastTokenEstimator
from magallan.ports.tokens import TokenCounter

TRUNCATION_MARKER = "\n... [truncated]"
SECTION_OVERHEAD_RESERVE = 24
MIN_FALLBACK_BODY_TOKENS = 8


@dataclass
class _PackState:
    query: str
    max_tokens: int
    base_wrapper_tokens: int
    symbols: list[SymbolChunk] = field(default_factory=list)
    edges: list[DependencyEdge] = field(default_factory=list)
    skeletons: list[FileSkeleton] = field(default_factory=list)
    spans_by_file: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    seen_symbol_ids: set[str] = field(default_factory=set)
    seen_skeleton_paths: set[str] = field(default_factory=set)
    used_tokens: int = 0


def _try_add_symbol(
    state: _PackState,
    symbol: SymbolChunk,
    cap_tokens: int,
    counter: TokenCounter,
) -> bool:
    if symbol.symbol_id in state.seen_symbol_ids:
        return False
    existing_spans = state.spans_by_file.get(symbol.file_path, ())
    if overlaps_span(symbol, existing_spans):
        return False
    block_tokens = counter.count_tokens(format_symbol_block(symbol))
    required_cost = max(block_tokens, symbol.token_count)
    section_pad = SECTION_OVERHEAD_RESERVE if not state.symbols else 2
    if state.used_tokens + required_cost + section_pad > cap_tokens:
        return False
    state.symbols.append(symbol)
    state.seen_symbol_ids.add(symbol.symbol_id)
    state.spans_by_file.setdefault(symbol.file_path, []).append(
        (symbol.start_line, symbol.end_line)
    )
    state.used_tokens += required_cost + section_pad
    return True


def _build_oversized_symbol_fallback(
    symbol: SymbolChunk,
    remaining_budget: int,
    counter: TokenCounter,
) -> SymbolChunk | None:
    empty_wrapper = symbol.model_copy(update={"body": "", "token_count": 0, "is_partial": True})
    wrapper_tokens = counter.count_tokens(format_symbol_block(empty_wrapper))
    marker_tokens = counter.count_tokens(TRUNCATION_MARKER)
    body_budget = remaining_budget - wrapper_tokens - marker_tokens - SECTION_OVERHEAD_RESERVE
    if body_budget < MIN_FALLBACK_BODY_TOKENS:
        return None
    truncated_body = counter.truncate_to_tokens(symbol.body, body_budget).rstrip()
    if not truncated_body:
        return None
    marked_body = f"{truncated_body}{TRUNCATION_MARKER}"
    new_token_count = counter.count_tokens(marked_body)
    return symbol.model_copy(
        update={
            "body": marked_body,
            "token_count": new_token_count,
            "is_partial": True,
        }
    )


def _build_oversized_skeleton_fallback(
    skeleton: FileSkeleton,
    remaining_budget: int,
    counter: TokenCounter,
) -> FileSkeleton | None:
    empty_wrapper = skeleton.model_copy(update={"skeleton_text": "x", "token_count": 1})
    wrapper_tokens = counter.count_tokens(format_skeleton_block(empty_wrapper))
    marker_tokens = counter.count_tokens(TRUNCATION_MARKER)
    body_budget = remaining_budget - wrapper_tokens - marker_tokens - SECTION_OVERHEAD_RESERVE
    if body_budget < MIN_FALLBACK_BODY_TOKENS:
        return None
    truncated_text = counter.truncate_to_tokens(skeleton.skeleton_text, body_budget).rstrip()
    if not truncated_text:
        return None
    marked_text = f"{truncated_text}{TRUNCATION_MARKER}"
    new_token_count = counter.count_tokens(marked_text)
    return skeleton.model_copy(
        update={"skeleton_text": marked_text, "token_count": new_token_count}
    )


def _admit_edges_within_reserve(
    state: _PackState,
    bundle: PackContextData,
    config: PackBudgetConfig,
    counter: TokenCounter,
) -> None:
    edge_cap = min(
        state.max_tokens,
        state.used_tokens + int(state.max_tokens * config.edge_reserve_ratio),
    )
    for edge in collect_ranked_edges(state.symbols, bundle, config.max_edges):
        edge_tokens = counter.count_tokens(format_edge_line(edge)) + 1
        extra_section = SECTION_OVERHEAD_RESERVE if not state.edges else 0
        if state.used_tokens + edge_tokens + extra_section > edge_cap:
            continue
        state.edges.append(edge)
        state.used_tokens += edge_tokens + extra_section


def _admit_skeletons(
    state: _PackState,
    bundle: PackContextData,
    config: PackBudgetConfig,
    counter: TokenCounter,
) -> None:
    candidates = collect_candidate_skeletons(state.symbols, bundle)
    for skeleton in candidates:
        if skeleton.file_path in state.seen_skeleton_paths:
            continue
        skel_tokens = max(
            counter.count_tokens(format_skeleton_block(skeleton)),
            skeleton.token_count,
        )
        extra_section = SECTION_OVERHEAD_RESERVE if not state.skeletons else 2
        if state.used_tokens + skel_tokens + extra_section <= state.max_tokens:
            state.skeletons.append(skeleton)
            state.seen_skeleton_paths.add(skeleton.file_path)
            state.used_tokens += skel_tokens + extra_section
    if not state.symbols and not state.skeletons and candidates and config.allow_oversized_fallback:
        fallback_skel = _build_oversized_skeleton_fallback(
            candidates[0], state.max_tokens - state.used_tokens, counter
        )
        if fallback_skel is not None:
            state.skeletons.append(fallback_skel)
            state.seen_skeleton_paths.add(fallback_skel.file_path)


def _build_candidate_packed(
    state: _PackState, total_tokens: int, naive_tokens: int
) -> PackedContext:
    return PackedContext(
        query=state.query,
        symbols=tuple(state.symbols),
        skeletons=tuple(state.skeletons),
        edges=tuple(state.edges),
        total_tokens=total_tokens,
        max_tokens=state.max_tokens,
        naive_full_file_tokens=naive_tokens,
    )


def _pop_lowest_priority_item(state: _PackState) -> bool:
    if state.edges:
        state.edges.pop()
        return True
    if state.skeletons:
        state.skeletons.pop()
        return True
    if state.symbols:
        state.symbols.pop()
        return True
    return False


def _finalize_packed_context(
    state: _PackState,
    bundle: PackContextData,
    counter: TokenCounter,
) -> PackedContext:
    while True:
        naive_tokens = compute_naive_baseline(state.symbols, state.skeletons, bundle)
        minimum_tokens = sum(chunk.token_count for chunk in state.symbols) + sum(
            skel.token_count for skel in state.skeletons
        )
        if minimum_tokens > state.max_tokens and _pop_lowest_priority_item(state):
            continue
        bounded_min = min(minimum_tokens, state.max_tokens)
        draft = _build_candidate_packed(state, bounded_min, naive_tokens)
        rendered_tokens = counter.count_tokens(render_packed_context(draft))
        final_tokens = max(rendered_tokens, bounded_min)
        if final_tokens <= state.max_tokens:
            return _build_candidate_packed(state, final_tokens, naive_tokens)
        if not _pop_lowest_priority_item(state):
            return _build_candidate_packed(state, bounded_min, naive_tokens)


def _measure_wrapper_tokens(query: str, max_tokens: int, counter: TokenCounter) -> int:
    dummy = PackedContext(
        query=query,
        total_tokens=0,
        max_tokens=max_tokens,
        naive_full_file_tokens=0,
    )
    return counter.count_tokens(render_packed_header(dummy)) + SECTION_OVERHEAD_RESERVE


def _compute_dynamic_reserve(bundle: PackContextData, config: PackBudgetConfig) -> int:
    has_skeletons = bool(bundle.skeletons_by_path or bundle.skeleton_hits)
    has_edges = bool(bundle.edges_by_file) and config.max_edges > 0
    skel_reserve = int(config.max_tokens * config.skeleton_reserve_ratio) if has_skeletons else 0
    edge_reserve = int(config.max_tokens * config.edge_reserve_ratio) if has_edges else 0
    return skel_reserve + edge_reserve


def _admit_oversized_symbol_if_empty(
    state: _PackState,
    candidates: Sequence[SymbolChunk],
    budget_cap: int,
    counter: TokenCounter,
) -> None:
    if state.symbols or not candidates:
        return
    fallback = _build_oversized_symbol_fallback(
        candidates[0], budget_cap - state.used_tokens, counter
    )
    if fallback is not None:
        _try_add_symbol(state, fallback, budget_cap, counter)


def pack_context(
    query: str,
    bundle: PackContextData,
    *,
    config: PackBudgetConfig | None = None,
    token_counter: TokenCounter | None = None,
) -> PackedContext:
    """Pack ranked symbols, edges, and collapsed skeletons strictly within max_tokens."""
    clean_query = require_non_blank(query, "query")
    pack_config = config or PackBudgetConfig()
    counter: TokenCounter = token_counter or FastTokenEstimator()
    if not bundle.search_hits and not bundle.skeleton_hits:
        return PackedContext(
            query=clean_query,
            total_tokens=0,
            max_tokens=pack_config.max_tokens,
            naive_full_file_tokens=0,
        )
    wrapper_tokens = _measure_wrapper_tokens(clean_query, pack_config.max_tokens, counter)
    state = _PackState(
        query=clean_query,
        max_tokens=pack_config.max_tokens,
        base_wrapper_tokens=wrapper_tokens,
        used_tokens=wrapper_tokens,
    )
    symbol_pass_cap = max(
        wrapper_tokens, pack_config.max_tokens - _compute_dynamic_reserve(bundle, pack_config)
    )
    candidates = dedupe_ranked_symbols(bundle.search_hits)
    for index, symbol in enumerate(candidates):
        _try_add_symbol(
            state, symbol, pack_config.max_tokens if index == 0 else symbol_pass_cap, counter
        )
    if pack_config.allow_oversized_fallback:
        _admit_oversized_symbol_if_empty(state, candidates, symbol_pass_cap, counter)
    _admit_edges_within_reserve(state, bundle, pack_config, counter)
    _admit_skeletons(state, bundle, pack_config, counter)
    for symbol in candidates:
        _try_add_symbol(state, symbol, pack_config.max_tokens, counter)
    if pack_config.allow_oversized_fallback:
        _admit_oversized_symbol_if_empty(state, candidates, pack_config.max_tokens, counter)
    return _finalize_packed_context(state, bundle, counter)
