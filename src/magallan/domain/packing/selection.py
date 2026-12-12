"""Pure span deduplication, edge ranking, and naive baseline helpers for packing."""

from collections.abc import Sequence

from magallan.domain.contracts import (
    DependencyEdge,
    FileSkeleton,
    SearchHit,
    SymbolChunk,
)
from magallan.domain.packing.contracts import PackContextData


def overlaps_span(candidate: SymbolChunk, existing_spans: Sequence[tuple[int, int]]) -> bool:
    """Return True if candidate's line range nests within or encloses an existing span."""
    for existing_start, existing_end in existing_spans:
        contains_existing = (
            candidate.start_line <= existing_start and candidate.end_line >= existing_end
        )
        inside_existing = (
            candidate.start_line >= existing_start and candidate.end_line <= existing_end
        )
        if contains_existing or inside_existing:
            return True
    return False


def compute_non_overlapping_symbol_tokens(symbols: Sequence[SymbolChunk]) -> int:
    """Sum token counts across non-overlapping outer symbol spans without double counting."""
    by_file: dict[str, list[SymbolChunk]] = {}
    for symbol in symbols:
        by_file.setdefault(symbol.file_path, []).append(symbol)
    total = 0
    for file_symbols in by_file.values():
        ordered = sorted(
            file_symbols,
            key=lambda chunk: (chunk.start_line, -chunk.end_line, chunk.symbol_id),
        )
        kept_spans: list[tuple[int, int]] = []
        for chunk in ordered:
            if overlaps_span(chunk, kept_spans):
                continue
            kept_spans.append((chunk.start_line, chunk.end_line))
            total += chunk.token_count
    return total


def estimate_file_naive_tokens(
    file_symbols: Sequence[SymbolChunk],
    skeleton: FileSkeleton | None,
) -> int:
    """Estimate full-file token cost from non-overlapping file symbols and skeleton headers."""
    symbol_tokens = compute_non_overlapping_symbol_tokens(file_symbols)
    skeleton_tokens = skeleton.token_count if skeleton is not None else 0
    if symbol_tokens == 0:
        return skeleton_tokens
    return symbol_tokens + skeleton_tokens


def dedupe_ranked_symbols(search_hits: Sequence[SearchHit]) -> tuple[SymbolChunk, ...]:
    """Deduplicate ranked SearchHits by symbol_id while preserving highest rank order."""
    seen_ids: set[str] = set()
    ordered: list[SymbolChunk] = []
    for hit in search_hits:
        symbol = hit.symbol
        if symbol.symbol_id in seen_ids:
            continue
        seen_ids.add(symbol.symbol_id)
        ordered.append(symbol)
    return tuple(ordered)


def collect_candidate_skeletons(
    packed_symbols: Sequence[SymbolChunk],
    bundle: PackContextData,
) -> tuple[FileSkeleton, ...]:
    """Order FileSkeleton candidates from packed symbol files first, then skeleton FTS hits."""
    seen_paths: set[str] = set()
    ordered: list[FileSkeleton] = []
    for symbol in packed_symbols:
        if symbol.file_path in seen_paths:
            continue
        skeleton = bundle.skeletons_by_path.get(symbol.file_path)
        if skeleton is not None:
            seen_paths.add(skeleton.file_path)
            ordered.append(skeleton)
    for skel_hit in bundle.skeleton_hits:
        skeleton = skel_hit.file_skeleton
        if skeleton.file_path not in seen_paths:
            seen_paths.add(skeleton.file_path)
            ordered.append(skeleton)
    if not packed_symbols and not bundle.skeleton_hits:
        for file_path in sorted(bundle.skeletons_by_path):
            if file_path not in seen_paths:
                seen_paths.add(file_path)
                ordered.append(bundle.skeletons_by_path[file_path])
    return tuple(ordered)


def collect_ranked_edges(
    packed_symbols: Sequence[SymbolChunk],
    bundle: PackContextData,
    max_edges: int,
) -> tuple[DependencyEdge, ...]:
    """Deduplicate and rank dependency edges touching packed symbols or files."""
    if max_edges <= 0:
        return ()
    active_names = {chunk.name for chunk in packed_symbols} | {
        chunk.qualified_name for chunk in packed_symbols
    }
    target_paths = {chunk.file_path for chunk in packed_symbols}
    seen_keys: set[tuple[str, str, str, str, int]] = set()
    scored_edges: list[tuple[int, str, int, str, str, DependencyEdge]] = []
    source_files = sorted(target_paths if target_paths else tuple(bundle.edges_by_file.keys()))
    for file_path in source_files:
        for edge in bundle.edges_by_file.get(file_path, ()):
            dedupe_key = (
                edge.source_file,
                edge.source_symbol,
                edge.target_name,
                edge.kind.value,
                edge.line_number,
            )
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)
            priority = _score_edge_priority(edge, active_names, target_paths)
            scored_edges.append(
                (
                    -priority,
                    edge.source_file,
                    edge.line_number,
                    edge.kind.value,
                    edge.target_name,
                    edge,
                )
            )
    scored_edges.sort()
    return tuple(entry[5] for entry in scored_edges[:max_edges])


def _score_edge_priority(
    edge: DependencyEdge,
    active_names: set[str],
    target_paths: set[str],
) -> int:
    if edge.source_symbol in active_names or edge.target_name in active_names:
        return 3
    if edge.target_file is not None and edge.target_file in target_paths:
        return 2
    if edge.source_file in target_paths:
        return 1
    return 0


def compute_naive_baseline(
    packed_symbols: Sequence[SymbolChunk],
    packed_skeletons: Sequence[FileSkeleton],
    bundle: PackContextData,
) -> int:
    """Compute naive full-file token baseline across all files included in PackedContext."""
    seen: set[str] = set()
    touched: list[str] = []
    for chunk in packed_symbols:
        if chunk.file_path not in seen:
            seen.add(chunk.file_path)
            touched.append(chunk.file_path)
    for skel in packed_skeletons:
        if skel.file_path not in seen:
            seen.add(skel.file_path)
            touched.append(skel.file_path)
    total = 0
    for file_path in touched:
        explicit_tokens = bundle.full_file_tokens_by_path.get(file_path)
        if explicit_tokens is not None:
            total += explicit_tokens
            continue
        symbol_tokens = sum(
            chunk.token_count for chunk in packed_symbols if chunk.file_path == file_path
        )
        file_skel: FileSkeleton | None = bundle.skeletons_by_path.get(file_path)
        total += max(symbol_tokens, file_skel.token_count if file_skel is not None else 0)
    return total
