"""Application service wiring HybridSearchService, IndexStore, and TokenCounter for packing."""

from magallan.app.hybrid_search import HybridSearchService
from magallan.config import MagallanSettings, load_settings
from magallan.domain.contracts import (
    DependencyEdge,
    FileSkeleton,
    FtsSkeletonHit,
    PackedContext,
    SearchHit,
    require_strict_int,
)
from magallan.domain.contracts.base import require_non_blank
from magallan.domain.packing import (
    LocationPackResult,
    PackBudgetConfig,
    PackContextData,
    PackedPromptResult,
    estimate_file_naive_tokens,
    pack_code_locations,
    pack_context,
    render_packed_context,
)
from magallan.domain.retrieval import validate_rerank_query
from magallan.ports import IndexStore, TokenCounter

MAX_PACK_FILES_FETCH = 12
MIN_FILES_BEFORE_SKELETON_FALLBACK = 3
SKELETON_FALLBACK_LIMIT = 8
MIN_SEARCH_LIMIT = 15


class ContextPackService:
    """Assemble token-budgeted PackedContext bundles and location summaries from the index."""

    def __init__(
        self,
        store: IndexStore,
        search_service: HybridSearchService,
        token_counter: TokenCounter,
        settings: MagallanSettings | None = None,
    ) -> None:
        self._store = store
        self._search_service = search_service
        self._token_counter = token_counter
        self._settings = settings or load_settings()

    def pack(
        self,
        query: str,
        *,
        config: PackBudgetConfig | None = None,
        use_semantic: bool = True,
        use_rerank: bool = True,
    ) -> PackedContext:
        """Search and pack intact symbols, edges, and skeletons within budget."""
        pack_config = config or PackBudgetConfig(max_tokens=self._settings.max_tokens)
        clean_query = validate_rerank_query(query, max_chars=self._settings.rerank_max_chars)
        search_hits = self._search_service.search(
            clean_query,
            limit=MIN_SEARCH_LIMIT,
            use_semantic=use_semantic,
            use_rerank=use_rerank,
        )
        bundle = self._build_context_bundle(clean_query, search_hits)
        return pack_context(
            clean_query,
            bundle,
            config=pack_config,
            token_counter=self._token_counter,
        )

    def pack_prompt(
        self,
        query: str,
        *,
        config: PackBudgetConfig | None = None,
        use_semantic: bool = True,
        use_rerank: bool = True,
    ) -> PackedPromptResult:
        """Return both the validated PackedContext and its deterministic markdown prompt."""
        packed = self.pack(
            query,
            config=config,
            use_semantic=use_semantic,
            use_rerank=use_rerank,
        )
        return PackedPromptResult(
            packed=packed,
            rendered_text=render_packed_context(packed),
        )

    def pack_locations(
        self,
        query: str,
        *,
        max_tokens: int | None = None,
        limit: int = 50,
    ) -> LocationPackResult:
        """Fetch exact code locations and pack compact file:line matches within budget."""
        clean_query = require_non_blank(query, "query")
        budget = max_tokens if max_tokens is not None else self._settings.max_tokens
        checked_limit = require_strict_int(limit, "limit", minimum=1)
        locations = self._store.find_code_locations(clean_query, limit=checked_limit)
        return pack_code_locations(
            clean_query,
            locations,
            max_tokens=budget,
            token_counter=self._token_counter,
        )

    def _build_context_bundle(
        self,
        clean_query: str,
        search_hits: tuple[SearchHit, ...],
    ) -> PackContextData:
        unique_paths = _collect_unique_paths(search_hits, limit=MAX_PACK_FILES_FETCH)
        skeleton_hits: tuple[FtsSkeletonHit, ...] = ()
        if len(unique_paths) < MIN_FILES_BEFORE_SKELETON_FALLBACK:
            skeleton_hits = self._store.search_skeletons_fts(
                clean_query, limit=SKELETON_FALLBACK_LIMIT
            )
            unique_paths = _merge_skeleton_paths(
                unique_paths, skeleton_hits, limit=MAX_PACK_FILES_FETCH
            )
        skeletons_by_path: dict[str, FileSkeleton] = {}
        edges_by_file: dict[str, tuple[DependencyEdge, ...]] = {}
        full_tokens_by_path: dict[str, int] = {}
        for skel_hit in skeleton_hits:
            skeletons_by_path[skel_hit.file_skeleton.file_path] = skel_hit.file_skeleton
        for file_path in unique_paths:
            skeleton = skeletons_by_path.get(file_path) or self._store.get_file_skeleton(file_path)
            if skeleton is not None:
                skeletons_by_path[file_path] = skeleton
            edges_by_file[file_path] = self._store.get_file_edges(file_path)
            file_symbols = self._store.get_file_symbols(file_path)
            full_tokens_by_path[file_path] = estimate_file_naive_tokens(file_symbols, skeleton)
        return PackContextData(
            search_hits=search_hits,
            skeletons_by_path=skeletons_by_path,
            edges_by_file=edges_by_file,
            skeleton_hits=skeleton_hits,
            full_file_tokens_by_path=full_tokens_by_path,
        )


def _collect_unique_paths(
    search_hits: tuple[SearchHit, ...],
    limit: int,
) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for hit in search_hits:
        path = hit.symbol.file_path
        if path in seen:
            continue
        seen.add(path)
        ordered.append(path)
        if len(ordered) >= limit:
            break
    return ordered


def _merge_skeleton_paths(
    existing_paths: list[str],
    skeleton_hits: tuple[FtsSkeletonHit, ...],
    limit: int,
) -> list[str]:
    seen = set(existing_paths)
    merged = list(existing_paths)
    for skel_hit in skeleton_hits:
        path = skel_hit.file_skeleton.file_path
        if path in seen:
            continue
        seen.add(path)
        merged.append(path)
        if len(merged) >= limit:
            break
    return merged
