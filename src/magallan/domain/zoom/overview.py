"""Pure Zoom 1 (repo overview) and Zoom 2 (folder overview) builders."""

from collections.abc import Sequence

from magallan.domain.contracts import DependencyEdge, FileSkeleton, SymbolChunk
from magallan.domain.zoom.budget import (
    assemble_budgeted_lines,
    assemble_budgeted_sections,
    first_docstring_line,
    format_compact_symbol_hint,
    resolve_zoom_counter,
    truncate_text_block,
    validate_zoom_budget,
)
from magallan.domain.zoom.contracts import (
    FolderStat,
    FolderSummaryInput,
    HubTargetStat,
    LanguageStat,
    OverviewSummaryInput,
    ZoomRenderResult,
)
from magallan.ports.tokens import TokenCounter

MAX_DOC_EXCERPT_TOKENS = 420
MIN_DOC_REMAINING_TOKENS = 48
MIN_LINE_SECTION_TOKENS = 64
MAX_DISPLAY_LANGUAGES = 8


def _format_languages_line(stats: Sequence[LanguageStat]) -> str:
    if not stats:
        return "none"
    parts = [
        f"{entry.language} ({entry.file_count} files, {entry.line_count} lines)"
        for entry in stats[:MAX_DISPLAY_LANGUAGES]
    ]
    if len(stats) > MAX_DISPLAY_LANGUAGES:
        parts.append(f"+{len(stats) - MAX_DISPLAY_LANGUAGES} more")
    return ", ".join(parts)


def _render_doc_section(
    doc_excerpts: Sequence[FileSkeleton],
    max_tokens: int,
    counter: TokenCounter,
) -> str:
    if not doc_excerpts:
        return ""
    doc_budget = min(MAX_DOC_EXCERPT_TOKENS, max(96, int(max_tokens * 0.20)))
    blocks: list[str] = ["## Project Summary (Docs / Manifests)"]
    remaining = doc_budget
    for doc in doc_excerpts[:2]:
        snippet = truncate_text_block(doc.skeleton_text.strip(), remaining, counter)
        if not snippet:
            continue
        block = f"### {doc.file_path}\n```{doc.language}\n{snippet}\n```"
        cost = counter.count_tokens(block)
        if cost <= remaining or len(blocks) == 1:
            blocks.append(block)
            remaining = max(0, remaining - cost)
        if remaining < MIN_DOC_REMAINING_TOKENS:
            break
    return "\n".join(blocks) if len(blocks) > 1 else ""


def _render_hubs_section(
    hubs: Sequence[HubTargetStat],
    max_tokens: int,
    counter: TokenCounter,
) -> str:
    if not hubs:
        return ""
    lines: list[str] = []
    for hub in hubs:
        hint = (
            " | ".join(format_compact_symbol_hint(sym) for sym in hub.symbols[:2])
            if hub.symbols
            else "_config/doc module_"
        )
        lines.append(f"- `{hub.file_path}` ({hub.incoming_edge_count}x refs): {hint}")
    rendered, _, _ = assemble_budgeted_lines(
        ["## Core Architectural Hubs"],
        lines,
        max(MIN_LINE_SECTION_TOKENS, int(max_tokens * 0.30)),
        counter,
        omitted_label="hub files",
    )
    return rendered


def _render_entrypoints_section(
    entrypoints: Sequence[SymbolChunk],
    max_tokens: int,
    counter: TokenCounter,
) -> str:
    if not entrypoints:
        return ""
    lines = [
        f"- `{sym.file_path}:{sym.start_line}` — {format_compact_symbol_hint(sym)}"
        for sym in entrypoints
    ]
    rendered, _, _ = assemble_budgeted_lines(
        ["## Key Entrypoints"],
        lines,
        max(MIN_LINE_SECTION_TOKENS, int(max_tokens * 0.22)),
        counter,
        omitted_label="entrypoints",
    )
    return rendered


def _format_folder_line(folder: FolderStat) -> str:
    langs = ", ".join(folder.languages[:3]) if folder.languages else "mixed"
    base = (
        f"- `{folder.folder_path}` ({folder.file_count} files, "
        f"{folder.symbol_count} symbols, {folder.line_count} lines, {langs})"
    )
    if folder.highlights:
        hints = "; ".join(format_compact_symbol_hint(sym) for sym in folder.highlights[:2])
        return f"{base}\n  Highlights: {hints}"
    return base


def _render_folders_section(
    folders: Sequence[FolderStat],
    total_folder_count: int,
    max_tokens: int,
    counter: TokenCounter,
) -> tuple[str, int]:
    if not folders:
        return "", 0
    lines = [_format_folder_line(folder) for folder in folders]
    rendered, _, shown_omitted = assemble_budgeted_lines(
        ["## Top Subsystems & Folders"],
        lines,
        max(96, int(max_tokens * 0.55)),
        counter,
        omitted_label="folders",
    )
    hidden_folders = max(0, total_folder_count - len(folders)) + shown_omitted
    return rendered, hidden_folders


def build_repo_overview(
    summary: OverviewSummaryInput,
    *,
    max_tokens: int | None = None,
    token_counter: TokenCounter | None = None,
) -> ZoomRenderResult:
    """Build Zoom 1 whole-repo overview using docs, hubs, entrypoints, and folder highlights."""
    budget = validate_zoom_budget(max_tokens)
    counter = resolve_zoom_counter(token_counter)
    if summary.total_files == 0:
        empty_text = "# Repo Overview\n_No indexed files found._"
        return ZoomRenderResult(
            zoom_level=1,
            zoom_name="repo_overview",
            target="*",
            found=False,
            rendered_text=empty_text,
            total_tokens=counter.count_tokens(empty_text),
            max_tokens=budget,
            omitted_count=0,
        )
    header = (
        f"# Repo Overview\n"
        f"Indexed: {summary.total_files} files | {summary.total_symbols} symbols | "
        f"{summary.total_lines} lines\n"
        f"Languages: {_format_languages_line(summary.language_stats)}"
    )
    doc_section = _render_doc_section(summary.doc_excerpts, budget, counter)
    entry_section = _render_entrypoints_section(summary.entrypoints, budget, counter)
    hub_section = _render_hubs_section(summary.hub_files, budget, counter)
    folder_section, hidden_folders = _render_folders_section(
        summary.folder_stats, summary.total_folder_count, budget, counter
    )
    rendered, used_tokens, section_omitted = assemble_budgeted_sections(
        header,
        (doc_section, hub_section, entry_section, folder_section),
        budget,
        counter,
    )
    return ZoomRenderResult(
        zoom_level=1,
        zoom_name="repo_overview",
        target="*",
        found=True,
        rendered_text=rendered,
        total_tokens=used_tokens,
        max_tokens=budget,
        omitted_count=hidden_folders + section_omitted,
    )


def _format_edge_summary(edge: DependencyEdge) -> str:
    target_suffix = f" -> {edge.target_file}" if edge.target_file else ""
    return (
        f"- `{edge.source_file}:{edge.line_number}` "
        f"`{edge.source_symbol}` --[{edge.kind.value}]--> `{edge.target_name}`{target_suffix}"
    )


def _render_folder_symbols(
    key_symbols: Sequence[SymbolChunk],
    max_tokens: int,
    counter: TokenCounter,
) -> str:
    if not key_symbols:
        return "## Key Symbols\n_No parsed functions or classes (config/doc files only)._"
    lines: list[str] = []
    for sym in key_symbols:
        doc = first_docstring_line(sym.docstring, max_chars=72)
        doc_part = f" — {doc}" if doc else ""
        lines.append(f"- `{sym.file_path}:{sym.start_line}` `{sym.qualified_name}`{doc_part}")
    rendered, _, _ = assemble_budgeted_lines(
        ["## Key Symbols"],
        lines,
        max(MIN_LINE_SECTION_TOKENS, int(max_tokens * 0.35)),
        counter,
        omitted_label="symbols",
    )
    return rendered


def build_folder_overview(
    folder_input: FolderSummaryInput,
    *,
    max_tokens: int | None = None,
    token_counter: TokenCounter | None = None,
) -> ZoomRenderResult:
    """Build Zoom 2 scoped overview for one directory/service prefix strictly inside budget."""
    budget = validate_zoom_budget(max_tokens)
    counter = resolve_zoom_counter(token_counter)
    target = folder_input.folder_path
    if folder_input.file_count == 0:
        empty_text = f"# Folder Overview: {target}\n_No indexed files found under `{target}`._"
        return ZoomRenderResult(
            zoom_level=2,
            zoom_name="folder_overview",
            target=target,
            found=False,
            rendered_text=empty_text,
            total_tokens=counter.count_tokens(empty_text),
            max_tokens=budget,
            omitted_count=0,
        )
    header = (
        f"# Folder Overview: {target}\n"
        f"Scope: {folder_input.file_count} files | {folder_input.symbol_count} symbols | "
        f"{folder_input.line_count} lines\n"
        f"Languages: {_format_languages_line(folder_input.language_stats)}"
    )
    sections: list[str] = []
    if folder_input.child_folders:
        sub_lines = [_format_folder_line(child) for child in folder_input.child_folders]
        sub_text, _, _ = assemble_budgeted_lines(
            ["## Subfolders"], sub_lines, max(64, int(budget * 0.25)), counter, "subfolders"
        )
        sections.append(sub_text)
    if folder_input.file_skeletons:
        file_lines = [
            f"- `{skel.file_path}` ({skel.language}, {skel.line_count} lines)"
            for skel in folder_input.file_skeletons
        ]
        files_text, _, _ = assemble_budgeted_lines(
            ["## Files"], file_lines, max(64, int(budget * 0.25)), counter, "files"
        )
        sections.append(files_text)
    sections.append(_render_folder_symbols(folder_input.key_symbols, budget, counter))
    cross_edges = [*folder_input.external_incoming, *folder_input.external_outgoing]
    if cross_edges:
        edge_lines = [_format_edge_summary(edge) for edge in cross_edges]
        edge_text, _, _ = assemble_budgeted_lines(
            ["## Cross-Module Dependencies"],
            edge_lines,
            max(64, int(budget * 0.25)),
            counter,
            "edges",
        )
        sections.append(edge_text)
    rendered, used_tokens, omitted = assemble_budgeted_sections(header, sections, budget, counter)
    return ZoomRenderResult(
        zoom_level=2,
        zoom_name="folder_overview",
        target=target,
        found=True,
        rendered_text=rendered,
        total_tokens=used_tokens,
        max_tokens=budget,
        omitted_count=omitted,
    )
