"""Shared read-only application orchestration for all 8 Zoom CLI commands."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from magallan.adapters.filesystem._editor_targets import validate_uninit_workspace
from magallan.adapters.storage import (
    SqliteIndexStore,
    SqliteZoomReader,
    resolve_workspace_storage_settings,
)
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.adapters.tokens import TiktokenCounter
from magallan.app.context_zoom import ContextZoomService
from magallan.config import MagallanSettings
from magallan.domain.contracts import IndexHealth, MagallanContract
from magallan.domain.indexing import clamp_mcp_max_tokens
from magallan.ports import Embedder, Reranker

_MIN_QUERY_TERM_LEN = 2


class ZoomCliStatus(StrEnum):
    """Structured outcome state shared across all 8 Zoom CLI commands."""

    OK = "ok"
    EMPTY = "empty"
    NOT_INDEXED = "not-indexed"
    CORRUPT_DB = "corrupt-db"
    NOT_FOUND = "not-found"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ZoomCliOptions:
    """Bundled inputs for read-only Zoom CLI queries."""

    workspace_root: Path
    target_or_query: str = ""
    use_local: bool = False
    max_tokens: int | None = None
    direction: str = "both"
    depth: int = 2
    explain: bool = False
    limit: int | None = None
    last_commit: bool = False
    embedder_builder: Callable[[MagallanSettings], Embedder] | None = None
    reranker_builder: Callable[[MagallanSettings], Reranker] | None = None
    data_dir_override: Path | None = None
    home_dir: Path | None = None


class ZoomCliOutcome(MagallanContract):
    """Structured Zoom CLI output returned in text or --json mode."""

    status: ZoomCliStatus
    command: str
    workspace_root: str
    storage_mode: str
    query: str = ""
    rendered_text: str = ""
    token_count: int = 0
    item_count: int = 0
    truncated: bool = False
    message: str = ""


def _stub_zoom(
    status: ZoomCliStatus,
    command: str,
    meta: tuple[str, str],
    message: str,
    *,
    query: str = "",
) -> ZoomCliOutcome:
    return ZoomCliOutcome(
        status=status,
        command=command,
        workspace_root=meta[0],
        storage_mode=meta[1],
        query=query,
        message=message,
    )


@contextmanager
def open_readonly_zoom(
    command: str,
    options: ZoomCliOptions,
) -> Iterator[
    tuple[ZoomCliOutcome | None, tuple[Path, MagallanSettings, IndexHealth, tuple[str, str]]]
]:
    """Validate workspace and DB health read-only before running a Zoom query."""
    resolved = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    settings_ro, record, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    meta = (record.workspace_root, record.storage_mode)
    health = inspect_db_readonly(db_path, settings_ro)
    ctx_tuple = (resolved, settings_ro, health, meta)
    if not health.db_exists:
        yield (
            _stub_zoom(
                ZoomCliStatus.NOT_INDEXED,
                command,
                meta,
                "This workspace is not indexed yet. Run 'magallan index' first.",
                query=options.target_or_query,
            ),
            ctx_tuple,
        )
        return
    if not health.is_healthy:
        reason = health.status_reason.value if health.status_reason is not None else "corrupt"
        yield (
            _stub_zoom(
                ZoomCliStatus.CORRUPT_DB,
                command,
                meta,
                f"Index DB is damaged ({reason}). Run 'magallan restore' or 'magallan rebuild'.",
                query=options.target_or_query,
            ),
            ctx_tuple,
        )
        return
    yield None, ctx_tuple


def _pick_matching_folder(query: str, store: SqliteIndexStore) -> str | None:
    terms = [
        part.lower() for part in query.replace("/", " ").split() if len(part) >= _MIN_QUERY_TERM_LEN
    ]
    if not terms:
        return None
    folders = {
        file_path.rsplit("/", 1)[0] for file_path in store.list_indexed_files() if "/" in file_path
    }
    best_folder: str | None = None
    best_score = 0
    for folder_path in sorted(folders):
        folder_lower = folder_path.lower()
        score = sum(1 for term in terms if term in folder_lower)
        if score > best_score:
            best_score = score
            best_folder = folder_path
    if best_folder is not None:
        return best_folder
    hits = store.find_code_locations(query, limit=5)
    if hits and "/" in hits[0].file_path:
        return hits[0].file_path.rsplit("/", 1)[0]
    return None


def run_overview_cli(options: ZoomCliOptions) -> ZoomCliOutcome:
    """Execute Zoom 1 (whole repo overview) or optional query-focused overview."""
    budget = clamp_mcp_max_tokens(options.max_tokens)
    with open_readonly_zoom("overview", options) as (guard_outcome, ctx):
        if guard_outcome is not None:
            return guard_outcome
        resolved, settings_ro, health, meta = ctx
        if health.total_files == 0:
            return _stub_zoom(
                ZoomCliStatus.EMPTY,
                "overview",
                meta,
                "No indexed files found in this workspace.",
                query=options.target_or_query,
            )
        store = SqliteIndexStore(resolved, settings=settings_ro)
        try:
            zoom_reader = SqliteZoomReader(resolved, settings=settings_ro)
            svc = ContextZoomService(store, zoom_reader, TiktokenCounter(), settings=settings_ro)
            query_text = options.target_or_query.strip()
            focus_path = _pick_matching_folder(query_text, store) if query_text else None
            rendered = svc.overview(path=focus_path, max_tokens=budget)
        finally:
            store.close()
    return ZoomCliOutcome(
        status=ZoomCliStatus.OK,
        command="overview",
        workspace_root=meta[0],
        storage_mode=meta[1],
        query=options.target_or_query,
        rendered_text=rendered.rendered_text,
        token_count=rendered.total_tokens,
        item_count=health.total_files,
        truncated=rendered.omitted_count > 0,
        message="Repo overview generated.",
    )


def _resolve_service_folder(raw_target: str, store: SqliteIndexStore) -> str | None:
    cleaned = raw_target.strip().replace("\\", "/").lstrip("./").strip("/")
    if not cleaned or ".." in Path(cleaned).parts:
        return None
    indexed_files = store.list_indexed_files()
    if any(path.startswith(f"{cleaned}/") for path in indexed_files):
        return cleaned
    if "/" in cleaned and cleaned in indexed_files:
        return cleaned.rsplit("/", 1)[0]
    return _pick_matching_folder(raw_target, store)


def run_service_cli(options: ZoomCliOptions) -> ZoomCliOutcome:
    """Execute Zoom 2 (single folder/service overview) from a path or plain-English prompt."""
    query_text = options.target_or_query.strip()
    if not query_text:
        return ZoomCliOutcome(
            status=ZoomCliStatus.NOT_FOUND,
            command="service",
            workspace_root=str(options.workspace_root),
            storage_mode="local" if options.use_local else "global",
            message='Pass a folder path or prompt, e.g. magallan service "auth".',
        )
    budget = clamp_mcp_max_tokens(options.max_tokens)
    with open_readonly_zoom("service", options) as (guard_outcome, ctx):
        if guard_outcome is not None:
            return guard_outcome
        resolved, settings_ro, health, meta = ctx
        if health.total_files == 0:
            return _stub_zoom(
                ZoomCliStatus.EMPTY,
                "service",
                meta,
                "No indexed files found in this workspace.",
                query=query_text,
            )
        store = SqliteIndexStore(resolved, settings=settings_ro)
        try:
            zoom_reader = SqliteZoomReader(resolved, settings=settings_ro)
            svc = ContextZoomService(store, zoom_reader, TiktokenCounter(), settings=settings_ro)
            folder = _resolve_service_folder(query_text, store)
            if folder is None:
                return _stub_zoom(
                    ZoomCliStatus.NOT_FOUND,
                    "service",
                    meta,
                    f"No matching indexed folder found for '{query_text}'.",
                    query=query_text,
                )
            rendered = svc.overview(path=folder, max_tokens=budget)
        finally:
            store.close()
    return ZoomCliOutcome(
        status=ZoomCliStatus.OK,
        command="service",
        workspace_root=meta[0],
        storage_mode=meta[1],
        query=query_text,
        rendered_text=rendered.rendered_text,
        token_count=rendered.total_tokens,
        item_count=health.total_files,
        truncated=rendered.omitted_count > 0,
        message=f"Service overview generated for '{folder}'.",
    )


__all__ = [
    "ZoomCliOptions",
    "ZoomCliOutcome",
    "ZoomCliStatus",
    "open_readonly_zoom",
    "run_overview_cli",
    "run_service_cli",
]
