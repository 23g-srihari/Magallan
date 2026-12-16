"""Read-only Zoom 6 hybrid semantic + FTS5 keyword search CLI orchestration."""

from pathlib import Path

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.git import SubprocessGitInspector
from magallan.adapters.rerank import get_shared_reranker
from magallan.adapters.storage import (
    SqliteIndexStore,
    SqliteVectorIndex,
    SqliteZoomReader,
)
from magallan.adapters.tokens import TiktokenCounter
from magallan.app._zoom_cli import (
    ZoomCliOptions,
    ZoomCliOutcome,
    ZoomCliStatus,
    _stub_zoom,
    open_readonly_zoom,
)
from magallan.app.context_packer import ContextPackService
from magallan.app.context_zoom import ContextZoomService
from magallan.app.hybrid_search import HybridSearchService
from magallan.app.index_command import load_safe_checkpoint
from magallan.config import MagallanSettings
from magallan.domain.contracts import IndexHealth
from magallan.domain.indexing import clamp_mcp_max_tokens, format_checkpoint_stop_alert
from magallan.domain.packing import PackBudgetConfig
from magallan.errors import MagallanError
from magallan.ports import Embedder, Reranker


def _load_optional_ai(
    settings_ro: MagallanSettings, options: ZoomCliOptions
) -> tuple[Embedder | None, Reranker | None, str]:
    embedder: Embedder | None = None
    reranker: Reranker | None = None
    try:
        embedder = (
            options.embedder_builder(settings_ro)
            if options.embedder_builder is not None
            else FastEmbedAdapter(settings=settings_ro)
        )
    except (MagallanError, OSError, RuntimeError) as exc:
        return None, None, f"Local AI model unavailable ({exc}); using exact keyword search."
    try:
        reranker = (
            options.reranker_builder(settings_ro)
            if options.reranker_builder is not None
            else get_shared_reranker(settings_ro)
        )
    except (MagallanError, OSError, RuntimeError):
        reranker = None
    return embedder, reranker, ""


def _format_explain_section(
    search_svc: HybridSearchService, query: str, *, use_ai: bool, limit: int = 6
) -> str:
    hits = search_svc.search(query, limit=limit, use_semantic=use_ai, use_rerank=use_ai)
    if not hits:
        return ""
    lines = ["", "Explain (ranking breakdown):"]
    for hit in hits:
        sym = hit.symbol
        rerank_note = f", rerank={hit.rerank_score:.3f}" if hit.rerank_score is not None else ""
        lines.append(
            f"  - {sym.name} ({sym.file_path}:{sym.start_line}) "
            f"[score={hit.final_score:.3f}, bm25={hit.bm25_score:.3f}, "
            f"vec={hit.vector_score:.3f}{rerank_note}]"
        )
    return "\n".join(lines)


def _build_search_text(
    prompt_text: str,
    search_svc: HybridSearchService,
    options: ZoomCliOptions,
    *,
    use_ai: bool,
    notes: tuple[str, str | None],
) -> str:
    ai_note, alert = notes
    text = prompt_text
    if options.explain:
        explain_limit = max(1, min(50, options.limit)) if options.limit else 6
        explain_block = _format_explain_section(
            search_svc, options.target_or_query.strip(), use_ai=use_ai, limit=explain_limit
        )
        text = f"{text}{explain_block}"
    prefix_parts = [f"[Note: {ai_note}]"] if ai_note else []
    if alert is not None:
        prefix_parts.append(f"[Magallan Alert: {alert}]")
    if prefix_parts:
        return "\n".join(prefix_parts) + f"\n\n{text}"
    return text


def _run_search_in_store(
    ctx: tuple[Path, MagallanSettings, IndexHealth, tuple[str, str]],
    query_text: str,
    budget: int,
    options: ZoomCliOptions,
) -> ZoomCliOutcome:
    resolved, settings_ro, health, meta = ctx
    has_vectors = health.embedded_symbols > 0
    alert = format_checkpoint_stop_alert(load_safe_checkpoint(resolved, settings_ro, health))
    embedder, reranker, ai_note = (
        _load_optional_ai(settings_ro, options) if has_vectors else (None, None, "")
    )
    use_ai = has_vectors and embedder is not None
    store = SqliteIndexStore(resolved, settings=settings_ro)
    vectors = SqliteVectorIndex(resolved, settings=settings_ro)
    try:
        tokens = TiktokenCounter(settings_ro.token_encoding)
        search_svc = HybridSearchService(
            store, vectors, embedder=embedder, reranker=reranker, settings=settings_ro
        )
        packer = ContextPackService(store, search_svc, tokens, settings=settings_ro)
        prompt = packer.pack_prompt(
            query_text,
            config=PackBudgetConfig(max_tokens=budget),
            use_semantic=use_ai,
            use_rerank=use_ai and reranker is not None,
        )
        item_count = len(prompt.packed.symbols) + len(prompt.packed.skeletons)
        if item_count == 0:
            return _stub_zoom(
                ZoomCliStatus.EMPTY,
                "search",
                meta,
                f"No matching code found for '{query_text}'.",
                query=query_text,
            )
        rendered_text = _build_search_text(
            prompt.rendered_text,
            search_svc,
            options,
            use_ai=use_ai,
            notes=(ai_note, alert),
        )
    finally:
        if embedder is not None:
            embedder.close()
        if reranker is not None:
            reranker.close()
        vectors.close()
        store.close()
    return ZoomCliOutcome(
        status=ZoomCliStatus.OK,
        command="search",
        workspace_root=meta[0],
        storage_mode=meta[1],
        query=query_text,
        rendered_text=rendered_text,
        token_count=prompt.packed.total_tokens,
        item_count=item_count,
        truncated=False,
        message=f"Found {item_count} relevant code item(s).",
    )


def run_search_cli(options: ZoomCliOptions) -> ZoomCliOutcome:
    """Execute Zoom 6 hybrid semantic + FTS5 keyword search packed inside token budget."""
    query_text = options.target_or_query.strip()
    if not query_text:
        return ZoomCliOutcome(
            status=ZoomCliStatus.NOT_FOUND,
            command="search",
            workspace_root=str(options.workspace_root),
            storage_mode="local" if options.use_local else "global",
            message='Pass a search question or keywords, e.g. magallan search "auth retry".',
        )
    budget = clamp_mcp_max_tokens(options.max_tokens)
    with open_readonly_zoom("search", options) as (guard_outcome, ctx):
        if guard_outcome is not None:
            return guard_outcome
        _resolved, _settings_ro, health, meta = ctx
        if health.total_files == 0:
            return _stub_zoom(
                ZoomCliStatus.EMPTY,
                "search",
                meta,
                "No indexed files found in this workspace.",
                query=query_text,
            )
        return _run_search_in_store(ctx, query_text, budget, options)


def _run_where_in_store(
    ctx: tuple[Path, MagallanSettings, IndexHealth, tuple[str, str]],
    query_text: str,
    budget: int,
    limit_val: int,
) -> ZoomCliOutcome:
    resolved, settings_ro, health, meta = ctx
    alert = format_checkpoint_stop_alert(load_safe_checkpoint(resolved, settings_ro, health))
    store = SqliteIndexStore(resolved, settings=settings_ro)
    vectors = SqliteVectorIndex(resolved, settings=settings_ro)
    try:
        tokens = TiktokenCounter(settings_ro.token_encoding)
        search_svc = HybridSearchService(store, vectors, settings=settings_ro)
        packer = ContextPackService(store, search_svc, tokens, settings=settings_ro)
        loc_result = packer.pack_locations(query_text, max_tokens=budget, limit=limit_val)
    finally:
        vectors.close()
        store.close()
    if loc_result.included_count == 0:
        return _stub_zoom(
            ZoomCliStatus.EMPTY,
            "where",
            meta,
            f"No exact locations found for '{query_text}'.",
            query=query_text,
        )
    text = (
        f"[Magallan Alert: {alert}]\n\n{loc_result.rendered_text}"
        if alert is not None
        else loc_result.rendered_text
    )
    return ZoomCliOutcome(
        status=ZoomCliStatus.OK,
        command="where",
        workspace_root=meta[0],
        storage_mode=meta[1],
        query=query_text,
        rendered_text=text,
        token_count=loc_result.total_tokens,
        item_count=loc_result.included_count,
        truncated=loc_result.omitted_count > 0,
        message=f"Found {loc_result.included_count} exact location(s).",
    )


def run_where_cli(options: ZoomCliOptions) -> ZoomCliOutcome:
    """Execute Zoom 7 fast exact file:line location lookup without loading AI models."""
    query_text = options.target_or_query.strip()
    if not query_text:
        return ZoomCliOutcome(
            status=ZoomCliStatus.NOT_FOUND,
            command="where",
            workspace_root=str(options.workspace_root),
            storage_mode="local" if options.use_local else "global",
            message=(
                'Pass an exact name, symbol, or error text, e.g. magallan where "WorkspaceJobLock".'
            ),
        )
    budget = clamp_mcp_max_tokens(options.max_tokens)
    limit_val = max(1, min(100, options.limit)) if options.limit is not None else 50
    with open_readonly_zoom("where", options) as (guard_outcome, ctx):
        if guard_outcome is not None:
            return guard_outcome
        _resolved, _settings_ro, health, meta = ctx
        if health.total_files == 0:
            return _stub_zoom(
                ZoomCliStatus.EMPTY,
                "where",
                meta,
                "No indexed files found in this workspace.",
                query=query_text,
            )
        return _run_where_in_store(ctx, query_text, budget, limit_val)


def run_changes_cli(options: ZoomCliOptions) -> ZoomCliOutcome:
    """Execute Zoom 8 git diff analysis mapped to affected symbols and covering tests."""
    since_ref = options.target_or_query.strip() or None
    budget = clamp_mcp_max_tokens(options.max_tokens)
    with open_readonly_zoom("changes", options) as (guard_outcome, ctx):
        if guard_outcome is not None:
            return guard_outcome
        resolved, settings_ro, health, meta = ctx
        if health.total_files == 0:
            return _stub_zoom(
                ZoomCliStatus.EMPTY,
                "changes",
                meta,
                "No indexed files found in this workspace.",
                query=since_ref or "",
            )
        if not (resolved / ".git").exists():
            return _stub_zoom(
                ZoomCliStatus.NOT_FOUND,
                "changes",
                meta,
                "This workspace is not a git repository (no .git folder found).",
                query=since_ref or "",
            )
        alert = format_checkpoint_stop_alert(load_safe_checkpoint(resolved, settings_ro, health))
        store = SqliteIndexStore(resolved, settings=settings_ro)
        try:
            zoom_reader = SqliteZoomReader(resolved, settings=settings_ro)
            tokens = TiktokenCounter(settings_ro.token_encoding)
            git_reader = SubprocessGitInspector(resolved)
            svc = ContextZoomService(
                store, zoom_reader, tokens, git_reader=git_reader, settings=settings_ro
            )
            rendered = svc.changes(
                since_ref,
                fallback_to_last_commit=options.last_commit,
                max_tokens=budget,
            )
        except (MagallanError, OSError) as exc:
            return _stub_zoom(
                ZoomCliStatus.NOT_FOUND,
                "changes",
                meta,
                f"Failed to read git changes: {exc}",
                query=since_ref or "",
            )
        finally:
            store.close()
    text = (
        f"[Magallan Alert: {alert}]\n\n{rendered.rendered_text}"
        if alert is not None
        else rendered.rendered_text
    )
    return ZoomCliOutcome(
        status=ZoomCliStatus.OK,
        command="changes",
        workspace_root=meta[0],
        storage_mode=meta[1],
        query=since_ref or "",
        rendered_text=text,
        token_count=rendered.total_tokens,
        item_count=1,
        truncated=rendered.omitted_count > 0,
        message="Git changes mapped to affected symbols and tests.",
    )


__all__ = ["run_changes_cli", "run_search_cli", "run_where_cli"]
