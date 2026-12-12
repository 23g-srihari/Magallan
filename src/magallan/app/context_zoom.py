"""Application service orchestrating all Zoom 1-5 and Zoom 8 context views."""

from magallan.app._zoom_graph import clean_zoom_path_arg, walk_graph_bundle
from magallan.config import MagallanSettings, load_settings
from magallan.domain.contracts import DependencyEdge, SymbolChunk, require_strict_int
from magallan.domain.contracts.base import require_non_blank
from magallan.domain.zoom import (
    ChangesZoomBundle,
    GitChangesSnapshot,
    ZoomDirection,
    ZoomRenderResult,
    build_changes_zoom,
    build_folder_overview,
    build_graph_zoom,
    build_repo_overview,
    build_skeleton_zoom,
    build_symbol_zoom,
)
from magallan.ports import GitChangeReader, IndexStore, TokenCounter, ZoomIndexReader

MAX_BFS_DEPTH = 3


def _extract_part_base_id(symbol: SymbolChunk) -> str | None:
    if symbol.parent_symbol_id and "#part_" in symbol.symbol_id:
        return symbol.parent_symbol_id
    if "#part_" in symbol.symbol_id:
        return symbol.symbol_id.split("#part_", maxsplit=1)[0]
    if symbol.part_count and symbol.part_count > 1:
        return symbol.symbol_id
    return None


class ContextZoomService:
    """Orchestrate Zoom 1, 2, 3, 4, 5, and 8 context views within strict token budgets."""

    def __init__(
        self,
        store: IndexStore,
        zoom_reader: ZoomIndexReader,
        token_counter: TokenCounter,
        git_reader: GitChangeReader | None = None,
        settings: MagallanSettings | None = None,
    ) -> None:
        self._store = store
        self._zoom_reader = zoom_reader
        self._token_counter = token_counter
        self._git_reader = git_reader
        self._settings = settings or load_settings()

    def overview(
        self,
        path: str | None = None,
        *,
        max_tokens: int | None = None,
        max_items: int = 16,
    ) -> ZoomRenderResult:
        """Build Zoom 1 (whole repo) or Zoom 2 (folder/service prefix) overview."""
        budget = max_tokens if max_tokens is not None else self._settings.max_tokens
        checked_items = require_strict_int(max_items, "max_items", minimum=1)
        if path is None or not path.strip():
            repo_data = self._zoom_reader.fetch_repo_overview_data(max_folders=checked_items)
            return build_repo_overview(
                repo_data, max_tokens=budget, token_counter=self._token_counter
            )
        clean_folder = require_non_blank(clean_zoom_path_arg(path).strip("/"), "path")
        folder_data = self._zoom_reader.fetch_folder_overview_data(
            clean_folder, max_items=checked_items
        )
        return build_folder_overview(
            folder_data, max_tokens=budget, token_counter=self._token_counter
        )

    def skeleton(
        self,
        file_path: str,
        *,
        include_edges: bool = True,
        max_tokens: int | None = None,
    ) -> ZoomRenderResult:
        """Build Zoom 3 collapsed file skeleton with prioritized imports and edges."""
        clean_path = require_non_blank(clean_zoom_path_arg(file_path), "file_path")
        budget = max_tokens if max_tokens is not None else self._settings.max_tokens
        file_skel = self._store.get_file_skeleton(clean_path)
        edges: tuple[DependencyEdge, ...] = ()
        if file_skel is not None and include_edges:
            edges = self._store.get_file_edges(file_skel.file_path)
        return build_skeleton_zoom(
            clean_path,
            file_skel,
            edges,
            max_tokens=budget,
            token_counter=self._token_counter,
        )

    def symbol(self, identifier: str, *, max_tokens: int | None = None) -> ZoomRenderResult:
        """Build Zoom 5 direct exact symbol view with multi-part and lookalike handling."""
        clean_id = require_non_blank(identifier, "identifier")
        budget = max_tokens if max_tokens is not None else self._settings.max_tokens
        matches = self._zoom_reader.lookup_symbols(clean_id, limit=25)
        part_chunks: tuple[SymbolChunk, ...] = ()
        if matches:
            base_id = _extract_part_base_id(matches[0])
            if base_id is not None:
                found_parts = self._zoom_reader.fetch_symbol_parts(base_id)
                if len(found_parts) > 1:
                    part_chunks = found_parts
        return build_symbol_zoom(
            clean_id,
            matches,
            part_chunks=part_chunks,
            max_tokens=budget,
            token_counter=self._token_counter,
        )

    def trace(
        self,
        target: str,
        *,
        direction: ZoomDirection | str = ZoomDirection.BOTH,
        max_depth: int = 2,
        max_tokens: int | None = None,
    ) -> ZoomRenderResult:
        """Build Zoom 4 dependency trace, reverse caller impact, and inheritance view."""
        clean_target = require_non_blank(target, "target")
        zoom_dir = direction if isinstance(direction, ZoomDirection) else ZoomDirection(direction)
        depth = min(MAX_BFS_DEPTH, require_strict_int(max_depth, "max_depth", minimum=1))
        budget = max_tokens if max_tokens is not None else self._settings.max_tokens
        bundle = walk_graph_bundle(self._store, self._zoom_reader, clean_target, zoom_dir, depth)
        return build_graph_zoom(
            bundle,
            direction=zoom_dir,
            max_tokens=budget,
            token_counter=self._token_counter,
        )

    def deps(
        self,
        target: str,
        *,
        max_depth: int = 2,
        max_tokens: int | None = None,
    ) -> ZoomRenderResult:
        """Convenience wrapper running Zoom 4 outgoing dependency trace."""
        return self.trace(
            target, direction=ZoomDirection.OUTGOING, max_depth=max_depth, max_tokens=max_tokens
        )

    def impact(
        self,
        target: str,
        *,
        max_depth: int = 2,
        max_tokens: int | None = None,
    ) -> ZoomRenderResult:
        """Convenience wrapper running Zoom 4 reverse blast-radius and covering-test impact."""
        return self.trace(
            target, direction=ZoomDirection.IMPACT, max_depth=max_depth, max_tokens=max_tokens
        )

    def changes(
        self,
        since: str | None = None,
        *,
        include_impact: bool = True,
        fallback_to_last_commit: bool = False,
        max_tokens: int | None = None,
    ) -> ZoomRenderResult:
        """Build Zoom 8 git changes summary mapped to touched symbols and covering tests."""
        budget = max_tokens if max_tokens is not None else self._settings.max_tokens
        if self._git_reader is None:
            snapshot = GitChangesSnapshot(is_git_repo=False, scope_label=since or "working-tree")
            return build_changes_zoom(
                ChangesZoomBundle(snapshot=snapshot),
                max_tokens=budget,
                token_counter=self._token_counter,
            )
        snapshot = self._git_reader.read_changes(
            since, fallback_to_last_commit=fallback_to_last_commit
        )
        touched_by_file: dict[str, tuple[SymbolChunk, ...]] = {}
        impact_edges: list[DependencyEdge] = []
        if snapshot.is_git_repo and snapshot.changes:
            touched_by_file, impact_edges = self._enrich_changes(snapshot, include_impact)
        bundle = ChangesZoomBundle(
            snapshot=snapshot,
            touched_symbols_by_file=touched_by_file,
            impact_edges=tuple(impact_edges),
        )
        return build_changes_zoom(bundle, max_tokens=budget, token_counter=self._token_counter)

    def _enrich_changes(
        self,
        snapshot: GitChangesSnapshot,
        include_impact: bool,
    ) -> tuple[dict[str, tuple[SymbolChunk, ...]], list[DependencyEdge]]:
        touched_by_file: dict[str, tuple[SymbolChunk, ...]] = {}
        target_names: list[str] = []
        target_files: list[str] = []
        for change in snapshot.changes:
            target_files.append(change.file_path)
            if not change.is_binary and change.changed_line_spans:
                symbols = self._zoom_reader.fetch_symbols_at_lines(
                    change.file_path, change.changed_line_spans, limit=25
                )
                if symbols:
                    touched_by_file[change.file_path] = symbols
                    target_names.extend(sym.name for sym in symbols)
                    target_names.extend(sym.qualified_name for sym in symbols)
        if not include_impact or (not target_names and not target_files):
            return touched_by_file, []
        unique_names = list(dict.fromkeys(target_names))[:30]
        unique_files = list(dict.fromkeys(target_files))[:20]
        incoming = self._zoom_reader.fetch_incoming_edges(
            target_names=unique_names, target_files=unique_files, limit=60
        )
        return touched_by_file, list(incoming)
