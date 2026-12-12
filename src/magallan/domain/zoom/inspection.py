"""Pure Zoom 3 (file skeleton) and Zoom 5 (exact symbol lookup) builders."""

from collections.abc import Sequence

from magallan.domain.contracts import DependencyEdge, EdgeKind, FileSkeleton, SymbolChunk
from magallan.domain.packing import format_edge_line
from magallan.domain.zoom.budget import (
    assemble_budgeted_lines,
    assemble_budgeted_sections,
    is_test_file_path,
    resolve_zoom_counter,
    truncate_text_block,
    validate_zoom_budget,
)
from magallan.domain.zoom.contracts import ZoomRenderResult
from magallan.ports.tokens import TokenCounter

SKELETON_HEADER_PAD = 18
SYMBOL_HEADER_PAD = 24
MIN_SKELETON_EDGE_TOKENS = 32
MIN_ALT_SYMBOLS_TOKENS = 48


def _prioritize_skeleton_edges(edges: Sequence[DependencyEdge]) -> list[DependencyEdge]:
    kind_rank = {
        EdgeKind.EXPORTS: 0,
        EdgeKind.IMPORTS: 1,
        EdgeKind.INHERITS: 2,
        EdgeKind.IMPLEMENTS: 2,
        EdgeKind.CALLS: 3,
    }
    return sorted(
        edges,
        key=lambda edge: (
            kind_rank.get(edge.kind, 4),
            edge.line_number,
            edge.target_name,
        ),
    )


def build_skeleton_zoom(
    target_path: str,
    skeleton: FileSkeleton | None,
    edges: Sequence[DependencyEdge] = (),
    *,
    max_tokens: int | None = None,
    token_counter: TokenCounter | None = None,
) -> ZoomRenderResult:
    """Build Zoom 3 collapsed FileSkeleton view with prioritized edges inside max_tokens."""
    budget = validate_zoom_budget(max_tokens)
    counter = resolve_zoom_counter(token_counter)
    if skeleton is None:
        missing_text = (
            f"# File Skeleton: {target_path}\n_File `{target_path}` was not found in the index._"
        )
        return ZoomRenderResult(
            zoom_level=3,
            zoom_name="file_skeleton",
            target=target_path,
            found=False,
            rendered_text=missing_text,
            total_tokens=counter.count_tokens(missing_text),
            max_tokens=budget,
            omitted_count=0,
        )
    header = (
        f"# File Skeleton: {skeleton.file_path}\n"
        f"Language: {skeleton.language} | Lines: {skeleton.line_count}"
    )
    fence_prefix, fence_suffix = f"```{skeleton.language}\n", "\n```"
    shell_tokens = counter.count_tokens(f"{header}\n\n{fence_prefix}{fence_suffix}")
    skel_budget = max(24, budget - shell_tokens - SKELETON_HEADER_PAD)
    bounded_body = truncate_text_block(skeleton.skeleton_text, skel_budget, counter)
    skel_block = f"{header}\n\n{fence_prefix}{bounded_body}{fence_suffix}"
    remaining_tokens = max(0, budget - counter.count_tokens(skel_block) - 8)
    edge_section, omitted_edges = "", 0
    if edges and remaining_tokens >= MIN_SKELETON_EDGE_TOKENS:
        edge_lines = [format_edge_line(edge) for edge in _prioritize_skeleton_edges(edges)]
        edge_section, _, omitted_edges = assemble_budgeted_lines(
            ["## Imports & Dependencies"], edge_lines, remaining_tokens, counter, "edges"
        )
    final_text = f"{skel_block}\n\n{edge_section}" if edge_section else skel_block
    if counter.count_tokens(final_text) > budget:
        final_text = counter.truncate_to_tokens(final_text, budget).rstrip()
    return ZoomRenderResult(
        zoom_level=3,
        zoom_name="file_skeleton",
        target=skeleton.file_path,
        found=True,
        rendered_text=final_text,
        total_tokens=counter.count_tokens(final_text),
        max_tokens=budget,
        omitted_count=omitted_edges,
    )


def _rank_symbol_candidates(
    identifier: str,
    candidates: Sequence[SymbolChunk],
) -> list[SymbolChunk]:
    return sorted(
        candidates,
        key=lambda chunk: (
            0 if chunk.symbol_id == identifier else 1,
            0 if chunk.qualified_name == identifier else 1,
            1 if is_test_file_path(chunk.file_path) else 0,
            chunk.part_index or 0,
            chunk.file_path,
            chunk.start_line,
        ),
    )


def _format_symbol_section(chunk: SymbolChunk, body_override: str | None = None) -> str:
    body = chunk.body if body_override is None else body_override
    part_tag = (
        f" [part {chunk.part_index}/{chunk.part_count}]"
        if chunk.is_partial and chunk.part_index and chunk.part_count
        else ""
    )
    span_label = f"{chunk.file_path}:{chunk.start_line}-{chunk.end_line}"
    return f"## {chunk.qualified_name}{part_tag} ({span_label})\n```{chunk.language}\n{body}\n```"


def _build_multipart_sections(
    chunks: Sequence[SymbolChunk],
    budget: int,
    header: str,
    counter: TokenCounter,
) -> tuple[list[str], int]:
    ordered = sorted(chunks, key=lambda chunk: (chunk.part_index or 0, chunk.start_line))
    sections: list[str] = []
    running = counter.count_tokens(header)
    for chunk in ordered:
        section = _format_symbol_section(chunk)
        section_tokens = counter.count_tokens(section) + 4
        if running + section_tokens <= budget:
            sections.append(section)
            running += section_tokens
            continue
        if not sections:
            shell = _format_symbol_section(chunk, "")
            avail = max(
                16, budget - counter.count_tokens(f"{header}\n\n{shell}") - SYMBOL_HEADER_PAD
            )
            trimmed = truncate_text_block(chunk.body, avail, counter)
            sections.append(_format_symbol_section(chunk, trimmed))
        return sections, len(ordered) - len(sections)
    return sections, 0


def build_symbol_zoom(
    identifier: str,
    matches: Sequence[SymbolChunk],
    *,
    part_chunks: Sequence[SymbolChunk] = (),
    max_tokens: int | None = None,
    token_counter: TokenCounter | None = None,
) -> ZoomRenderResult:
    """Build Zoom 5 exact symbol lookup, handling multi-part chunks and ambiguous lookalikes."""
    budget = validate_zoom_budget(max_tokens)
    counter = resolve_zoom_counter(token_counter)
    if not matches and not part_chunks:
        missing = f"# Symbol: {identifier}\n_No indexed symbol matched `{identifier}`._"
        return ZoomRenderResult(
            zoom_level=5,
            zoom_name="exact_symbol",
            target=identifier,
            found=False,
            rendered_text=missing,
            total_tokens=counter.count_tokens(missing),
            max_tokens=budget,
            omitted_count=0,
        )
    header = f"# Symbol Lookup: {identifier}"
    target_chunks = (
        list(part_chunks) if part_chunks else _rank_symbol_candidates(identifier, matches)
    )
    initial_slice = target_chunks if part_chunks else target_chunks[:1]
    sections, omitted_matches = _build_multipart_sections(initial_slice, budget, header, counter)
    if not part_chunks and len(target_chunks) > 1:
        alt_lines = [
            f"- `{chunk.file_path}:{chunk.start_line}` `{chunk.qualified_name}` ({chunk.symbol_id})"
            for chunk in target_chunks[1:]
        ]
        alt_budget = max(
            MIN_ALT_SYMBOLS_TOKENS,
            budget - counter.count_tokens("\n\n".join([header, *sections])) - 16,
        )
        alt_text, _, alt_omitted = assemble_budgeted_lines(
            ["## Other Matching Symbols"], alt_lines, alt_budget, counter, "matches"
        )
        if alt_budget >= MIN_ALT_SYMBOLS_TOKENS:
            sections.append(alt_text)
        omitted_matches += alt_omitted
    rendered, total_tokens, sec_omitted = assemble_budgeted_sections(
        header, sections, budget, counter
    )
    return ZoomRenderResult(
        zoom_level=5,
        zoom_name="exact_symbol",
        target=identifier,
        found=True,
        rendered_text=rendered,
        total_tokens=total_tokens,
        max_tokens=budget,
        omitted_count=omitted_matches + sec_omitted,
    )
