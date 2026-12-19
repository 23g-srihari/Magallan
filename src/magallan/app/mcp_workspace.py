"""Thread-safe MCP workspace runtime orchestrating lazy services and all 8 zoom levels."""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.git import SubprocessGitInspector
from magallan.adapters.rerank import get_shared_reranker
from magallan.adapters.storage import (
    SqliteCheckpointStore,
    SqliteIndexStore,
    SqliteVectorIndex,
    SqliteZoomReader,
    resolve_workspace_storage_settings,
)
from magallan.adapters.tokens import TiktokenCounter
from magallan.app._mcp_root import ensure_workspace_indexed, resolve_safe_codebase_root
from magallan.app.context_packer import ContextPackService
from magallan.app.context_zoom import ContextZoomService
from magallan.app.hybrid_search import HybridSearchService
from magallan.app.indexing_service import IndexingDependencies
from magallan.config import MagallanSettings, load_settings
from magallan.domain.indexing import (
    AUTO_INDEX_MAX_FILES,
    clamp_mcp_max_tokens,
    format_checkpoint_stop_alert,
    validate_mcp_relative_path,
)
from magallan.domain.packing import PackBudgetConfig
from magallan.domain.zoom import ZoomDirection
from magallan.errors import MagallanError
from magallan.ports import Embedder, Reranker

EmbedderBuilder = Callable[[MagallanSettings], Embedder]
RerankerBuilder = Callable[[MagallanSettings], Reranker]
DepsFactory = Callable[[Path], IndexingDependencies]


@dataclass
class _WorkspaceContext:
    root: Path
    settings: MagallanSettings
    store: SqliteIndexStore
    vectors: SqliteVectorIndex
    zoom_reader: SqliteZoomReader
    checkpoints: SqliteCheckpointStore
    tokens: TiktokenCounter
    git_reader: SubprocessGitInspector
    embedder: Embedder | None = None
    reranker: Reranker | None = None

    def close(self) -> None:
        if self.embedder is not None:
            self.embedder.close()
            self.embedder = None
        if self.reranker is not None:
            self.reranker.close()
            self.reranker = None
        self.store.close()
        self.vectors.close()


class McpWorkspaceRuntime:
    """Serve all 8 zoom levels lazily across isolated workspace databases."""

    def __init__(
        self,
        *,
        default_root: Path | None = None,
        settings: MagallanSettings | None = None,
        embedder_builder: EmbedderBuilder | None = None,
        reranker_builder: RerankerBuilder | None = None,
    ) -> None:
        self._default_root = default_root
        self._settings = settings or load_settings()
        self._embedder_builder = embedder_builder
        self._reranker_builder = reranker_builder
        self._auto_index_max_files = AUTO_INDEX_MAX_FILES
        self._allow_auto_index = False
        self._indexing_deps_factory: DepsFactory | None = None
        self._use_global_storage = False
        self._data_dir_override: Path | None = None
        self._lock = threading.RLock()
        self._contexts: dict[Path, _WorkspaceContext] = {}

    def configure_auto_index(
        self,
        *,
        max_files: int = AUTO_INDEX_MAX_FILES,
        allow_auto_index: bool = False,
        deps_factory: DepsFactory | None = None,
        use_global_storage: bool = False,
        data_dir_override: Path | None = None,
    ) -> None:
        """Configure auto-index opt-in, threshold, test deps, and AppData global storage."""
        self._auto_index_max_files = max_files
        self._allow_auto_index = allow_auto_index
        self._indexing_deps_factory = deps_factory
        self._use_global_storage = use_global_storage
        self._data_dir_override = data_dir_override

    def __enter__(self) -> "McpWorkspaceRuntime":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close all open SQLite stores, vectors, and lazy ONNX handles cleanly."""
        with self._lock:
            cached = list(self._contexts.values())
            self._contexts.clear()
        for ctx in cached:
            ctx.close()

    def _effective_settings(
        self, workspace_root: Path, *, write_meta: bool = True
    ) -> MagallanSettings:
        if not self._use_global_storage or self._settings.index_storage_dir is not None:
            return self._settings
        effective, _, _ = resolve_workspace_storage_settings(
            workspace_root,
            base_settings=self._settings,
            use_local=False,
            data_dir_override=self._data_dir_override,
            write_meta=write_meta,
        )
        return effective

    def _acquire_context(self, workspace_root: str = "") -> tuple[_WorkspaceContext, str | None]:
        resolved = resolve_safe_codebase_root(
            workspace_root, settings=self._settings, default_root=self._default_root
        )
        effective_settings = self._effective_settings(resolved, write_meta=True)
        notice = ensure_workspace_indexed(
            resolved,
            effective_settings,
            auto_index_max_files=self._auto_index_max_files,
            allow_auto_index=self._allow_auto_index,
            deps_factory=self._indexing_deps_factory,
        )
        with self._lock:
            ctx = self._contexts.get(resolved)
            if ctx is None:
                ctx = _WorkspaceContext(
                    root=resolved,
                    settings=effective_settings,
                    store=SqliteIndexStore(resolved, settings=effective_settings),
                    vectors=SqliteVectorIndex(resolved, settings=effective_settings),
                    zoom_reader=SqliteZoomReader(resolved, settings=effective_settings),
                    checkpoints=SqliteCheckpointStore(resolved, settings=effective_settings),
                    tokens=TiktokenCounter(effective_settings.token_encoding),
                    git_reader=SubprocessGitInspector(resolved),
                )
                self._contexts[resolved] = ctx
            return ctx, notice

    def _zoom_service(self, ctx: _WorkspaceContext) -> ContextZoomService:
        return ContextZoomService(
            ctx.store, ctx.zoom_reader, ctx.tokens, ctx.git_reader, settings=ctx.settings
        )

    @staticmethod
    def _with_stop_alert(ctx: _WorkspaceContext, body: str) -> str:
        alert = format_checkpoint_stop_alert(ctx.checkpoints.load_checkpoint())
        return f"[Magallan Alert: {alert}]\n\n{body}" if alert is not None else body

    def _ensure_ai_models(self, ctx: _WorkspaceContext) -> tuple[Embedder, Reranker]:
        with self._lock:
            if ctx.embedder is None:
                ctx.embedder = (
                    self._embedder_builder(ctx.settings)
                    if self._embedder_builder is not None
                    else FastEmbedAdapter(settings=ctx.settings)
                )
            if ctx.reranker is None:
                ctx.reranker = (
                    self._reranker_builder(ctx.settings)
                    if self._reranker_builder is not None
                    else get_shared_reranker(ctx.settings)
                )
            return ctx.embedder, ctx.reranker

    def get_repo_overview(
        self, path: str = "", max_tokens: int = 3000, workspace_root: str = ""
    ) -> str:
        """Render Zoom 1 whole-repo or Zoom 2 folder overview within token budget."""
        ctx, notice = self._acquire_context(workspace_root)
        if notice is not None:
            return notice
        budget = clamp_mcp_max_tokens(max_tokens, default_tokens=self._settings.max_tokens)
        scoped_path = validate_mcp_relative_path(path) if path.strip() else None
        return self._with_stop_alert(
            ctx, self._zoom_service(ctx).overview(scoped_path, max_tokens=budget).rendered_text
        )

    def get_skeleton(self, file_path: str, max_tokens: int = 1500, workspace_root: str = "") -> str:
        """Render Zoom 3 collapsed file outline with imports and edges."""
        clean_file = validate_mcp_relative_path(file_path)
        ctx, notice = self._acquire_context(workspace_root)
        if notice is not None:
            return notice
        budget = clamp_mcp_max_tokens(max_tokens, default_tokens=self._settings.skeleton_max_tokens)
        return self._with_stop_alert(
            ctx, self._zoom_service(ctx).skeleton(clean_file, max_tokens=budget).rendered_text
        )

    def get_symbol_deps(
        self,
        symbol_name: str,
        direction: str = "both",
        max_depth: int = 2,
        max_tokens: int = 3000,
        workspace_root: str = "",
    ) -> str:
        """Render Zoom 4 forward trace, reverse impact, covering tests, and inheritance."""
        clean_symbol = symbol_name.strip()
        if not clean_symbol:
            raise ValueError("symbol_name must not be blank.")
        zoom_dir = ZoomDirection(direction.strip().lower())
        ctx, notice = self._acquire_context(workspace_root)
        if notice is not None:
            return notice
        budget = clamp_mcp_max_tokens(max_tokens, default_tokens=self._settings.max_tokens)
        return self._with_stop_alert(
            ctx,
            self._zoom_service(ctx)
            .trace(clean_symbol, direction=zoom_dir, max_depth=max_depth, max_tokens=budget)
            .rendered_text,
        )

    def get_symbol(self, symbol_name: str, max_tokens: int = 3000, workspace_root: str = "") -> str:
        """Render Zoom 5 exact function, class, or method implementation."""
        clean_symbol = symbol_name.strip()
        if not clean_symbol:
            raise ValueError("symbol_name must not be blank.")
        ctx, notice = self._acquire_context(workspace_root)
        if notice is not None:
            return notice
        budget = clamp_mcp_max_tokens(max_tokens, default_tokens=self._settings.max_tokens)
        return self._with_stop_alert(
            ctx, self._zoom_service(ctx).symbol(clean_symbol, max_tokens=budget).rendered_text
        )

    def search_code(
        self,
        query: str,
        max_tokens: int = 3000,
        locations_only: bool = False,
        workspace_root: str = "",
    ) -> str:
        """Render Zoom 6 hybrid token-packed context or Zoom 7 file:line locations."""
        clean_query = query.strip()
        if not clean_query:
            raise ValueError("query must not be blank.")
        ctx, notice = self._acquire_context(workspace_root)
        if notice is not None:
            return notice
        budget = clamp_mcp_max_tokens(max_tokens, default_tokens=self._settings.max_tokens)
        health = ctx.store.health()
        has_vectors = health.embedded_symbols > 0
        embedder, reranker = self._ensure_ai_models(ctx) if has_vectors else (None, None)
        search_svc = HybridSearchService(
            ctx.store, ctx.vectors, embedder=embedder, reranker=reranker, settings=ctx.settings
        )
        packer = ContextPackService(ctx.store, search_svc, ctx.tokens, settings=ctx.settings)
        if locations_only:
            return self._with_stop_alert(
                ctx, packer.pack_locations(clean_query, max_tokens=budget).rendered_text
            )
        prompt = packer.pack_prompt(
            clean_query,
            config=PackBudgetConfig(max_tokens=budget),
            use_semantic=has_vectors,
            use_rerank=has_vectors,
        )
        return self._with_stop_alert(ctx, prompt.rendered_text)

    def get_recent_changes(
        self, since: str = "", max_tokens: int = 3000, workspace_root: str = ""
    ) -> str:
        """Render Zoom 8 git diff summary mapped to touched symbols and covering tests."""
        ctx, notice = self._acquire_context(workspace_root)
        if notice is not None:
            return notice
        budget = clamp_mcp_max_tokens(max_tokens, default_tokens=self._settings.max_tokens)
        scope = since.strip() or None
        return self._with_stop_alert(
            ctx,
            self._zoom_service(ctx)
            .changes(scope, fallback_to_last_commit=True, max_tokens=budget)
            .rendered_text,
        )

    def index_status(self, workspace_root: str = "") -> str:
        """Inspect index health, file/symbol/vector counts, and progressive checkpoint state."""
        resolved = resolve_safe_codebase_root(
            workspace_root, settings=self._settings, default_root=self._default_root
        )
        effective_settings = self._effective_settings(resolved, write_meta=False)
        with SqliteIndexStore(resolved, settings=effective_settings) as store:
            health = store.health()
        checkpoint = SqliteCheckpointStore(resolved, settings=effective_settings).load_checkpoint()
        mode_label = (
            "Short-Card AI ready"
            if health.embedded_symbols > 0
            else ("Instant Mode (FTS5/AST ready)" if health.total_files > 0 else "Not indexed yet")
        )
        cp_note = (
            f"{checkpoint.mode.value} ({checkpoint.status.value}, phase {checkpoint.phase})"
            if checkpoint is not None
            else "none"
        )
        alert = format_checkpoint_stop_alert(checkpoint)
        alert_line = f"\nAlert: {alert}" if alert is not None else ""
        action_line = (
            "\nAction: Not indexed yet — ask the user to choose Fast vs Smart mode "
            "before running `magallan index`."
            if health.total_files == 0
            else ""
        )
        return (
            f"Workspace: {resolved.as_posix()}\n"
            f"State: {mode_label} | DB Healthy: {health.is_healthy}\n"
            f"Files: {health.total_files} | Symbols: {health.total_symbols} "
            f"| Embedded Vectors: {health.embedded_symbols}\n"
            f"Checkpoint: {cp_note}{alert_line}{action_line}"
        )


def format_mcp_tool_error(exc: Exception) -> str:
    """Convert domain, validation, or unexpected errors cleanly without crashing stdio."""
    if isinstance(exc, MagallanError):
        return f"Magallan Error [{exc.code}]: {exc.message}"
    return f"Invalid input: {exc}"
