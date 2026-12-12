"""Deterministic markdown prompt and exact-location renderers for packed context."""

from collections.abc import Sequence

from magallan.config import DEFAULT_MAX_TOKENS, MAX_PACK_TOKENS, MIN_PACK_TOKENS
from magallan.domain.contracts import (
    CodeLocation,
    DependencyEdge,
    FileSkeleton,
    PackedContext,
    SymbolChunk,
    require_strict_int,
)
from magallan.domain.contracts.base import require_non_blank
from magallan.domain.packing.contracts import LocationPackResult
from magallan.domain.tokenization import FastTokenEstimator
from magallan.ports.tokens import TokenCounter

ELLIPSIS_SUFFIX = "..."


def format_symbol_block(symbol: SymbolChunk) -> str:
    """Render one intact or partial SymbolChunk with path, line span, and fenced body."""
    header = (
        f"### Symbol: {symbol.qualified_name} "
        f"({symbol.file_path}:{symbol.start_line}-{symbol.end_line})"
    )
    return f"{header}\n```{symbol.language}\n{symbol.body}\n```"


def format_skeleton_block(skeleton: FileSkeleton) -> str:
    """Render one collapsed FileSkeleton block with language tag and line count."""
    header = (
        f"### Skeleton: {skeleton.file_path} ({skeleton.language}, {skeleton.line_count} lines)"
    )
    return f"{header}\n```{skeleton.language}\n{skeleton.skeleton_text}\n```"


def format_edge_line(edge: DependencyEdge) -> str:
    """Render one dependency edge line cleanly for prompt context."""
    target_suffix = f" -> {edge.target_file}" if edge.target_file else ""
    return (
        f"- {edge.source_file}:{edge.line_number} | "
        f"{edge.source_symbol} --[{edge.kind.value}]--> {edge.target_name}{target_suffix}"
    )


def render_packed_header(packed: PackedContext) -> str:
    """Render the header line summarizing query, budget usage, and token savings."""
    savings_pct = round(packed.token_savings_ratio * 100.0, 1)
    return (
        f"# Context for: {packed.query}\n"
        f"Budget: {packed.total_tokens}/{packed.max_tokens} tokens "
        f"({savings_pct}% saved vs ~{packed.naive_full_file_tokens} full-file tokens)"
    )


def render_packed_context(packed: PackedContext) -> str:
    """Render a validated PackedContext deterministically into prompt-ready markdown."""
    sections: list[str] = [render_packed_header(packed)]
    if packed.symbols:
        symbol_blocks = "\n\n".join(format_symbol_block(chunk) for chunk in packed.symbols)
        sections.append(f"## Primary Symbols\n{symbol_blocks}")
    if packed.edges:
        edge_lines = "\n".join(format_edge_line(edge) for edge in packed.edges)
        sections.append(f"## Dependencies\n{edge_lines}")
    if packed.skeletons:
        skeleton_blocks = "\n\n".join(format_skeleton_block(skel) for skel in packed.skeletons)
        sections.append(f"## Surrounding File Skeletons\n{skeleton_blocks}")
    if not packed.symbols and not packed.edges and not packed.skeletons:
        sections.append("_No matching code context found._")
    return "\n\n".join(sections)


def _dedupe_locations(locations: Sequence[CodeLocation]) -> list[CodeLocation]:
    seen: set[tuple[str, int]] = set()
    unique: list[CodeLocation] = []
    for location in locations:
        coord = (location.file_path, location.line_number)
        if coord in seen:
            continue
        seen.add(coord)
        unique.append(location)
    return unique


def _format_location_line(
    location: CodeLocation,
    max_line_tokens: int,
    counter: TokenCounter,
) -> str:
    snippet = " ".join(location.line_text.strip().split())
    prefix = f"- {location.file_path}:{location.line_number} | "
    full_line = f"{prefix}{snippet}"
    if counter.count_tokens(full_line) <= max_line_tokens:
        return full_line
    prefix_tokens = counter.count_tokens(prefix + ELLIPSIS_SUFFIX)
    snippet_budget = max(4, max_line_tokens - prefix_tokens)
    trimmed = counter.truncate_to_tokens(snippet, snippet_budget).rstrip()
    return f"{prefix}{trimmed}{ELLIPSIS_SUFFIX}"


def _render_location_payload(header: str, lines: Sequence[str], omitted: int) -> str:
    body = "\n".join(lines) if lines else "_Budget too small for entry._"
    footer = f"\n... (+{omitted} more locations omitted)" if omitted > 0 else ""
    return f"{header}{body}{footer}"


def _trim_location_lines(
    header: str,
    lines: list[str],
    total_locations: int,
    budget: int,
    counter: TokenCounter,
) -> tuple[str, int, int]:
    rendered = _render_location_payload(header, lines, total_locations - len(lines))
    while lines and counter.count_tokens(rendered) > budget:
        lines.pop()
        rendered = _render_location_payload(header, lines, total_locations - len(lines))
    if counter.count_tokens(rendered) > budget:
        rendered = counter.truncate_to_tokens(rendered, budget)
    return rendered, len(lines), total_locations - len(lines)


def _assemble_location_text(
    clean_query: str,
    unique_locations: Sequence[CodeLocation],
    budget: int,
    counter: TokenCounter,
) -> tuple[str, int, int]:
    header = f"# Locations for: {clean_query}\n"
    if not unique_locations:
        empty_text = f"{header}_No matching locations found._"
        if counter.count_tokens(empty_text) > budget:
            empty_text = counter.truncate_to_tokens(empty_text, budget)
        return empty_text, 0, 0
    lines: list[str] = []
    footer_reserve = counter.count_tokens("\n... (+9999 more locations omitted)")
    per_line_cap = max(16, budget - counter.count_tokens(header) - footer_reserve)
    for idx, location in enumerate(unique_locations):
        candidate_line = _format_location_line(location, per_line_cap, counter)
        omitted = len(unique_locations) - (idx + 1)
        trial = _render_location_payload(header, [*lines, candidate_line], omitted)
        if counter.count_tokens(trial) > budget:
            break
        lines.append(candidate_line)
    return _trim_location_lines(header, lines, len(unique_locations), budget, counter)


def pack_code_locations(
    query: str,
    locations: Sequence[CodeLocation],
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    token_counter: TokenCounter | None = None,
) -> LocationPackResult:
    """Pack exact CodeLocation matches into deterministic file:line lines within max_tokens."""
    clean_query = require_non_blank(query, "query")
    budget = require_strict_int(max_tokens, "max_tokens", minimum=MIN_PACK_TOKENS)
    if budget > MAX_PACK_TOKENS:
        raise ValueError(f"max_tokens must not exceed {MAX_PACK_TOKENS}.")
    counter: TokenCounter = token_counter or FastTokenEstimator()
    unique_locations = _dedupe_locations(locations)
    rendered_text, included, omitted = _assemble_location_text(
        clean_query, unique_locations, budget, counter
    )
    total_tokens = counter.count_tokens(rendered_text)
    return LocationPackResult(
        query=clean_query,
        rendered_text=rendered_text,
        included_count=included,
        omitted_count=omitted,
        total_tokens=total_tokens,
        max_tokens=budget,
    )
