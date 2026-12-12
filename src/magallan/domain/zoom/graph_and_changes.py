"""Pure Zoom 4 (flow/impact/inheritance) and Zoom 8 (git changes) context builders."""

from collections.abc import Sequence

from magallan.domain.contracts import DependencyEdge, SymbolChunk
from magallan.domain.packing import format_edge_line
from magallan.domain.zoom.budget import (
    assemble_budgeted_lines,
    assemble_budgeted_sections,
    format_compact_symbol_hint,
    is_test_file_path,
    resolve_zoom_counter,
    validate_zoom_budget,
)
from magallan.domain.zoom.contracts import (
    ChangesZoomBundle,
    GitFileChange,
    GraphZoomBundle,
    ZoomDirection,
    ZoomRenderResult,
)
from magallan.ports.tokens import TokenCounter

MIN_GRAPH_SECTION_TOKENS = 64
MAX_DISPLAY_LINE_SPANS = 4


def _dedupe_edges(edges: Sequence[DependencyEdge]) -> list[DependencyEdge]:
    seen: set[tuple[str, str, str, str, int]] = set()
    unique: list[DependencyEdge] = []
    for edge in edges:
        key = (
            edge.source_file,
            edge.source_symbol,
            edge.target_name,
            edge.kind.value,
            edge.line_number,
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(edge)
    return unique


def _build_edge_section(
    title: str,
    edges: Sequence[DependencyEdge],
    section_budget: int,
    counter: TokenCounter,
) -> tuple[str, int]:
    if not edges:
        return "", 0
    lines = [format_edge_line(edge) for edge in _dedupe_edges(edges)]
    rendered, _, omitted = assemble_budgeted_lines(
        [f"## {title}"], lines, section_budget, counter, "edges"
    )
    return rendered, omitted


def _collect_graph_sections(
    graph: GraphZoomBundle,
    direction: ZoomDirection,
    section_cap: int,
    counter: TokenCounter,
) -> tuple[list[str], int]:
    covering_tests = [edge for edge in graph.incoming_edges if is_test_file_path(edge.source_file)]
    prod_callers = [
        edge for edge in graph.incoming_edges if not is_test_file_path(edge.source_file)
    ]
    raw_groups: list[tuple[str, Sequence[DependencyEdge]]] = []
    if direction in {ZoomDirection.INCOMING, ZoomDirection.IMPACT, ZoomDirection.BOTH}:
        raw_groups.extend(
            [
                ("Covering Tests (Re-run Recommended)", covering_tests),
                ("Implementations & Inheritance", graph.inheritance_edges),
                ("Incoming Callers & Importers", prod_callers),
            ]
        )
    if direction in {ZoomDirection.OUTGOING, ZoomDirection.BOTH}:
        raw_groups.append(("Outgoing Calls & Imports", graph.outgoing_edges))
    sections: list[str] = []
    omitted_edges = graph.truncated_edges
    for title, edge_group in raw_groups:
        sec_text, sec_omitted = _build_edge_section(title, edge_group, section_cap, counter)
        if sec_text:
            sections.append(sec_text)
        omitted_edges += sec_omitted
    return sections, omitted_edges


def build_graph_zoom(
    graph: GraphZoomBundle,
    *,
    direction: ZoomDirection = ZoomDirection.BOTH,
    max_tokens: int | None = None,
    token_counter: TokenCounter | None = None,
) -> ZoomRenderResult:
    """Build Zoom 4 dependency trace, reverse impact, covering tests, and inheritance view."""
    budget = validate_zoom_budget(max_tokens)
    counter = resolve_zoom_counter(token_counter)
    has_graph = bool(
        graph.resolved_symbols
        or graph.resolved_file
        or graph.outgoing_edges
        or graph.incoming_edges
        or graph.inheritance_edges
    )
    if not has_graph:
        empty_text = (
            f"# Dependency & Impact View: {graph.target}\n"
            f"_No indexed symbol, file, or edges found for `{graph.target}`._"
        )
        return ZoomRenderResult(
            zoom_level=4,
            zoom_name="dependency_impact",
            target=graph.target,
            found=False,
            rendered_text=empty_text,
            total_tokens=counter.count_tokens(empty_text),
            max_tokens=budget,
            omitted_count=0,
        )
    header = f"# Dependency & Impact View: {graph.target} (mode={direction.value})"
    section_cap = max(MIN_GRAPH_SECTION_TOKENS, int(budget * 0.35))
    built_sections, omitted_edges = _collect_graph_sections(graph, direction, section_cap, counter)
    if not built_sections:
        built_sections.append("_Target exists in index, with zero recorded dependency edges._")
    rendered, total_tokens, sec_omitted = assemble_budgeted_sections(
        header, built_sections, budget, counter
    )
    return ZoomRenderResult(
        zoom_level=4,
        zoom_name="dependency_impact",
        target=graph.target,
        found=True,
        rendered_text=rendered,
        total_tokens=total_tokens,
        max_tokens=budget,
        omitted_count=omitted_edges + sec_omitted,
    )


def _format_changed_file_line(change: GitFileChange) -> str:
    path_label = (
        f"`{change.previous_path}` -> `{change.file_path}`"
        if change.previous_path
        else f"`{change.file_path}`"
    )
    tags: list[str] = [change.status.value]
    if change.is_binary:
        tags.append("binary")
    if change.changed_line_spans:
        shown_spans = change.changed_line_spans[:MAX_DISPLAY_LINE_SPANS]
        span_text = ", ".join(f"L{start}-{end}" for start, end in shown_spans)
        if len(change.changed_line_spans) > MAX_DISPLAY_LINE_SPANS:
            span_text += f", +{len(change.changed_line_spans) - MAX_DISPLAY_LINE_SPANS}"
        tags.append(span_text)
    return f"- [{', '.join(tags)}] {path_label}"


def _flatten_touched_symbols(bundle: ChangesZoomBundle) -> list[SymbolChunk]:
    ordered: list[SymbolChunk] = []
    seen_ids: set[str] = set()
    for file_path in sorted(bundle.touched_symbols_by_file):
        for symbol in bundle.touched_symbols_by_file[file_path]:
            if symbol.symbol_id in seen_ids:
                continue
            seen_ids.add(symbol.symbol_id)
            ordered.append(symbol)
    return ordered


def _collect_changes_sections(
    bundle: ChangesZoomBundle,
    budget: int,
    counter: TokenCounter,
) -> tuple[list[str], int]:
    section_cap = max(MIN_GRAPH_SECTION_TOKENS, int(budget * 0.40))
    file_lines = [_format_changed_file_line(change) for change in bundle.snapshot.changes]
    file_section, _, omitted_total = assemble_budgeted_lines(
        ["## Changed Files"], file_lines, section_cap, counter, "files"
    )
    sections: list[str] = [file_section]
    touched = _flatten_touched_symbols(bundle)
    if touched:
        sym_lines = [
            f"- `{sym.file_path}:{sym.start_line}-{sym.end_line}`"
            f" — {format_compact_symbol_hint(sym)}"
            for sym in touched
        ]
        sym_sec, _, sym_omitted = assemble_budgeted_lines(
            ["## Modified Symbols"], sym_lines, section_cap, counter, "symbols"
        )
        sections.append(sym_sec)
        omitted_total += sym_omitted
    test_impacts = [edge for edge in bundle.impact_edges if is_test_file_path(edge.source_file)]
    prod_impacts = [edge for edge in bundle.impact_edges if not is_test_file_path(edge.source_file)]
    for title, group in (
        ("Impacted Covering Tests", test_impacts),
        ("Impacted Callers", prod_impacts),
    ):
        edge_sec, edge_omit = _build_edge_section(
            title, group, max(64, int(budget * 0.25)), counter
        )
        if edge_sec:
            sections.append(edge_sec)
        omitted_total += edge_omit
    return sections, omitted_total


def build_changes_zoom(
    bundle: ChangesZoomBundle,
    *,
    max_tokens: int | None = None,
    token_counter: TokenCounter | None = None,
) -> ZoomRenderResult:
    """Build Zoom 8 git changes summary cross-linked to affected symbols and covering tests."""
    budget = validate_zoom_budget(max_tokens)
    counter = resolve_zoom_counter(token_counter)
    snapshot = bundle.snapshot
    if not snapshot.is_git_repo:
        non_git = "# Git Changes\n_Workspace is not a git repository or git is unavailable._"
        return ZoomRenderResult(
            zoom_level=8,
            zoom_name="git_changes",
            target=snapshot.scope_label,
            found=False,
            rendered_text=non_git,
            total_tokens=counter.count_tokens(non_git),
            max_tokens=budget,
            omitted_count=0,
        )
    header = f"# Git Changes ({snapshot.scope_label})"
    if not snapshot.changes:
        note_text = snapshot.note or "Working tree is clean (no uncommitted changes)."
        clean_text = f"{header}\n_{note_text}_"
        return ZoomRenderResult(
            zoom_level=8,
            zoom_name="git_changes",
            target=snapshot.scope_label,
            found=True,
            rendered_text=clean_text,
            total_tokens=counter.count_tokens(clean_text),
            max_tokens=budget,
            omitted_count=0,
        )
    sections, omitted_total = _collect_changes_sections(bundle, budget, counter)
    rendered, total_tokens, sec_omitted = assemble_budgeted_sections(
        header, sections, budget, counter
    )
    return ZoomRenderResult(
        zoom_level=8,
        zoom_name="git_changes",
        target=snapshot.scope_label,
        found=True,
        rendered_text=rendered,
        total_tokens=total_tokens,
        max_tokens=budget,
        omitted_count=omitted_total + sec_omitted,
    )
