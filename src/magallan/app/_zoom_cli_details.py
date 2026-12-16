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


__all__ = ["run_outline_cli"]
