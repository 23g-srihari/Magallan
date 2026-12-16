"""Read-only Zoom 3-8 CLI query resolution and execution helpers."""

from pathlib import Path

from magallan.adapters.storage import SqliteIndexStore, SqliteZoomReader
from magallan.adapters.tokens import TiktokenCounter
from magallan.app._zoom_cli import (
    _MIN_QUERY_TERM_LEN,
    ZoomCliOptions,
    ZoomCliOutcome,
    ZoomCliStatus,
    _stub_zoom,
    open_readonly_zoom,
)
from magallan.app.context_zoom import ContextZoomService
from magallan.domain.indexing import clamp_mcp_max_tokens
from magallan.domain.zoom import ZoomDirection


def _resolve_outline_file(
    raw_target: str, store: SqliteIndexStore
) -> tuple[str | None, str | None]:
    cleaned = raw_target.strip().replace("\\", "/").lstrip("./").strip("/")
    if not cleaned or ".." in Path(cleaned).parts:
        return None, None
    indexed_files = store.list_indexed_files()
    if cleaned in indexed_files:
        return cleaned, None
    if any(path.startswith(f"{cleaned}/") for path in indexed_files):
        return None, f"'{cleaned}' is a folder — use 'magallan service {cleaned}' instead."
    by_name = sorted(
        path for path in indexed_files if Path(path).name == cleaned or Path(path).stem == cleaned
    )
    resolved_match: str | None = by_name[0] if by_name else None
    if resolved_match is None:
        terms = [
            part.lower()
            for part in cleaned.replace("/", " ").split()
            if len(part) >= _MIN_QUERY_TERM_LEN
        ]
        if terms:
            by_path = sorted(
                (sum(1 for term in terms if term in path.lower()), path) for path in indexed_files
            )
            best_score, best_path = max(by_path, default=(0, ""))
            resolved_match = best_path if best_score > 0 else None
    if resolved_match is None:
        hits = store.find_code_locations(raw_target, limit=5)
        resolved_match = hits[0].file_path if hits else None
    return resolved_match, None


def run_outline_cli(options: ZoomCliOptions) -> ZoomCliOutcome:
    """Execute Zoom 3 (collapsed file outline without bodies) from a file path or prompt."""
    query_text = options.target_or_query.strip()
    if not query_text:
        return ZoomCliOutcome(
            status=ZoomCliStatus.NOT_FOUND,
            command="outline",
            workspace_root=str(options.workspace_root),
            storage_mode="local" if options.use_local else "global",
            message='Pass a file path or prompt, e.g. magallan outline "src/app.py".',
        )
    budget = clamp_mcp_max_tokens(options.max_tokens)
    with open_readonly_zoom("outline", options) as (guard_outcome, ctx):
        if guard_outcome is not None:
            return guard_outcome
        resolved, settings_ro, health, meta = ctx
        if health.total_files == 0:
            return _stub_zoom(
                ZoomCliStatus.EMPTY,
                "outline",
                meta,
                "No indexed files found in this workspace.",
                query=query_text,
            )
        store = SqliteIndexStore(resolved, settings=settings_ro)
        try:
            zoom_reader = SqliteZoomReader(resolved, settings=settings_ro)
            svc = ContextZoomService(store, zoom_reader, TiktokenCounter(), settings=settings_ro)
            file_path, folder_hint = _resolve_outline_file(query_text, store)
            if folder_hint is not None:
                return _stub_zoom(
                    ZoomCliStatus.NOT_FOUND, "outline", meta, folder_hint, query=query_text
                )
            if file_path is None:
                return _stub_zoom(
                    ZoomCliStatus.NOT_FOUND,
                    "outline",
                    meta,
                    f"No matching indexed file found for '{query_text}'.",
                    query=query_text,
                )
            rendered = svc.skeleton(file_path, max_tokens=budget)
        finally:
            store.close()
    return ZoomCliOutcome(
        status=ZoomCliStatus.OK,
        command="outline",
        workspace_root=meta[0],
        storage_mode=meta[1],
        query=query_text,
        rendered_text=rendered.rendered_text,
        token_count=rendered.total_tokens,
        item_count=1,
        truncated=rendered.omitted_count > 0,
        message=f"File outline generated for '{file_path}'.",
    )


_DIRECTION_ALIASES: dict[str, ZoomDirection] = {
    "both": ZoomDirection.BOTH,
    "deps": ZoomDirection.OUTGOING,
    "outgoing": ZoomDirection.OUTGOING,
    "incoming": ZoomDirection.INCOMING,
    "impact": ZoomDirection.IMPACT,
}


def resolve_symbol_target(
    raw_query: str,
    store: SqliteIndexStore,
    zoom_reader: SqliteZoomReader,
) -> str | None:
    """Resolve an exact symbol name or natural-language prompt to an indexed symbol."""
    cleaned = raw_query.strip()
    if not cleaned:
        return None
    if zoom_reader.lookup_symbols(cleaned, limit=5):
        return cleaned
    tokens = [
        part.strip("`'\".,?!()")
        for part in cleaned.split()
        if len(part.strip("`'\".,?!()")) >= _MIN_QUERY_TERM_LEN
    ]
    for token in reversed(tokens):
        if zoom_reader.lookup_symbols(token, limit=5):
            return token
    hits = store.find_code_locations(cleaned, limit=5)
    for hit in hits:
        syms = store.get_file_symbols(hit.file_path)
        for sym in syms:
            if any(tok.lower() in sym.name.lower() for tok in tokens):
                return sym.qualified_name or sym.name
        if syms:
            return syms[0].qualified_name or syms[0].name
    return None


def run_impact_cli(options: ZoomCliOptions) -> ZoomCliOutcome:
    """Execute Zoom 4 dependency/impact graph trace from a symbol name or prompt."""
    query_text = options.target_or_query.strip()
    if not query_text:
        return ZoomCliOutcome(
            status=ZoomCliStatus.NOT_FOUND,
            command="impact",
            workspace_root=str(options.workspace_root),
            storage_mode="local" if options.use_local else "global",
            message='Pass a symbol name or prompt, e.g. magallan impact "AuthService.login".',
        )
    zoom_dir = _DIRECTION_ALIASES.get(options.direction.strip().lower())
    if zoom_dir is None:
        return ZoomCliOutcome(
            status=ZoomCliStatus.FAILED,
            command="impact",
            workspace_root=str(options.workspace_root),
            storage_mode="local" if options.use_local else "global",
            query=query_text,
            message=(
                f"Invalid --direction '{options.direction}'. "
                "Use both, deps, impact, incoming, or outgoing."
            ),
        )
    budget = clamp_mcp_max_tokens(options.max_tokens)
    with open_readonly_zoom("impact", options) as (guard_outcome, ctx):
        if guard_outcome is not None:
            return guard_outcome
        resolved, settings_ro, health, meta = ctx
        if health.total_files == 0:
            return _stub_zoom(
                ZoomCliStatus.EMPTY,
                "impact",
                meta,
                "No indexed files found in this workspace.",
                query=query_text,
            )
        store = SqliteIndexStore(resolved, settings=settings_ro)
        try:
            zoom_reader = SqliteZoomReader(resolved, settings=settings_ro)
            svc = ContextZoomService(store, zoom_reader, TiktokenCounter(), settings=settings_ro)
            symbol_target = resolve_symbol_target(query_text, store, zoom_reader)
            rendered = (
                svc.trace(
                    symbol_target,
                    direction=zoom_dir,
                    max_depth=max(1, min(3, options.depth)),
                    max_tokens=budget,
                )
                if symbol_target is not None
                else None
            )
        finally:
            store.close()
    if rendered is None or not rendered.found:
        return _stub_zoom(
            ZoomCliStatus.NOT_FOUND,
            "impact",
            meta,
            f"No matching indexed symbol found for '{query_text}'.",
            query=query_text,
        )
    return ZoomCliOutcome(
        status=ZoomCliStatus.OK,
        command="impact",
        workspace_root=meta[0],
        storage_mode=meta[1],
        query=query_text,
        rendered_text=rendered.rendered_text,
        token_count=rendered.total_tokens,
        item_count=1,
        truncated=rendered.omitted_count > 0,
        message=f"Dependency trace generated for '{symbol_target}'.",
    )


def run_show_cli(options: ZoomCliOptions) -> ZoomCliOutcome:
    """Execute Zoom 5 exact full symbol source view from a symbol name or prompt."""
    query_text = options.target_or_query.strip()
    if not query_text:
        return ZoomCliOutcome(
            status=ZoomCliStatus.NOT_FOUND,
            command="show",
            workspace_root=str(options.workspace_root),
            storage_mode="local" if options.use_local else "global",
            message='Pass a symbol name or prompt, e.g. magallan show "AuthService.login".',
        )
    budget = clamp_mcp_max_tokens(options.max_tokens)
    with open_readonly_zoom("show", options) as (guard_outcome, ctx):
        if guard_outcome is not None:
            return guard_outcome
        resolved, settings_ro, health, meta = ctx
        if health.total_files == 0:
            return _stub_zoom(
                ZoomCliStatus.EMPTY,
                "show",
                meta,
                "No indexed files found in this workspace.",
                query=query_text,
            )
        store = SqliteIndexStore(resolved, settings=settings_ro)
        try:
            cleaned_file = query_text.replace("\\", "/").lstrip("./").strip("/")
            if cleaned_file in store.list_indexed_files():
                return _stub_zoom(
                    ZoomCliStatus.NOT_FOUND,
                    "show",
                    meta,
                    f"'{cleaned_file}' is a file — use 'magallan outline {cleaned_file}'.",
                    query=query_text,
                )
            zoom_reader = SqliteZoomReader(resolved, settings=settings_ro)
            svc = ContextZoomService(store, zoom_reader, TiktokenCounter(), settings=settings_ro)
            symbol_target = resolve_symbol_target(query_text, store, zoom_reader)
            rendered = (
                svc.symbol(symbol_target, max_tokens=budget) if symbol_target is not None else None
            )
        finally:
            store.close()
    if rendered is None or not rendered.found:
        return _stub_zoom(
            ZoomCliStatus.NOT_FOUND,
            "show",
            meta,
            f"No matching indexed symbol found for '{query_text}'.",
            query=query_text,
        )
    return ZoomCliOutcome(
        status=ZoomCliStatus.OK,
        command="show",
        workspace_root=meta[0],
        storage_mode=meta[1],
        query=query_text,
        rendered_text=rendered.rendered_text,
        token_count=rendered.total_tokens,
        item_count=1,
        truncated=rendered.omitted_count > 0,
        message=f"Symbol source rendered for '{symbol_target}'.",
    )


__all__ = ["resolve_symbol_target", "run_impact_cli", "run_outline_cli", "run_show_cli"]
