"""Cycle-safe bounded graph BFS helpers supporting ContextZoomService."""

from magallan.domain.contracts import DependencyEdge, EdgeKind, SymbolChunk
from magallan.domain.zoom import GraphZoomBundle, ZoomDirection
from magallan.ports import IndexStore, ZoomIndexReader

PER_HOP_EDGE_LIMIT = 100


def clean_zoom_path_arg(raw_path: str) -> str:
    """Normalize caller repo paths into POSIX form without leading ./ markers."""
    return raw_path.strip().replace("\\", "/").lstrip("./")


def walk_graph_bundle(
    store: IndexStore,
    zoom_reader: ZoomIndexReader,
    clean_target: str,
    zoom_dir: ZoomDirection,
    depth: int,
) -> GraphZoomBundle:
    """Walk bounded outgoing, incoming, and inheritance edges for one zoom target."""
    matched_syms = zoom_reader.lookup_symbols(clean_target, limit=15)
    normalized_path = clean_zoom_path_arg(clean_target)
    file_skel = (
        store.get_file_skeleton(normalized_path)
        if "/" in clean_target or "." in clean_target
        else None
    )
    seed_names, seed_files = _collect_seeds(clean_target, matched_syms, file_skel is not None)
    outgoing: tuple[DependencyEdge, ...] = ()
    incoming: tuple[DependencyEdge, ...] = ()
    inheritance: tuple[DependencyEdge, ...] = ()
    truncated = 0
    if zoom_dir in {ZoomDirection.OUTGOING, ZoomDirection.BOTH}:
        outgoing, out_trunc = _bfs_outgoing(zoom_reader, seed_files, seed_names, depth)
        truncated += out_trunc
    if zoom_dir in {ZoomDirection.INCOMING, ZoomDirection.IMPACT, ZoomDirection.BOTH}:
        incoming, in_trunc = _bfs_incoming(zoom_reader, seed_names, seed_files, depth)
        truncated += in_trunc
        inheritance = zoom_reader.fetch_edges_by_kind(
            kinds=(EdgeKind.INHERITS, EdgeKind.IMPLEMENTS),
            target_names=seed_names,
            target_files=seed_files,
            limit=50,
        )
    return GraphZoomBundle(
        target=clean_target,
        resolved_symbols=matched_syms,
        resolved_file=file_skel.file_path if file_skel is not None else None,
        outgoing_edges=outgoing,
        incoming_edges=incoming,
        inheritance_edges=inheritance,
        truncated_edges=truncated,
    )


def _bfs_outgoing(
    zoom_reader: ZoomIndexReader,
    seed_files: list[str],
    seed_names: list[str],
    depth: int,
) -> tuple[tuple[DependencyEdge, ...], int]:
    collected: list[DependencyEdge] = []
    visited_nodes: set[str] = set(seed_files) | set(seed_names)
    frontier_files, frontier_names = list(seed_files), list(seed_names)
    truncated = 0
    for _ in range(depth):
        if not frontier_files and not frontier_names:
            break
        batch = zoom_reader.fetch_outgoing_edges(
            source_files=frontier_files,
            source_symbols=frontier_names,
            limit=PER_HOP_EDGE_LIMIT,
        )
        if len(batch) >= PER_HOP_EDGE_LIMIT:
            truncated += 1
        collected.extend(batch)
        frontier_files, frontier_names = _advance_outgoing_frontier(batch, visited_nodes)
    return tuple(collected), truncated


def _bfs_incoming(
    zoom_reader: ZoomIndexReader,
    seed_names: list[str],
    seed_files: list[str],
    depth: int,
) -> tuple[tuple[DependencyEdge, ...], int]:
    collected: list[DependencyEdge] = []
    visited_nodes: set[str] = set(seed_files) | set(seed_names)
    frontier_names, frontier_files = list(seed_names), list(seed_files)
    truncated = 0
    for _ in range(depth):
        if not frontier_names and not frontier_files:
            break
        batch = zoom_reader.fetch_incoming_edges(
            target_names=frontier_names,
            target_files=frontier_files,
            limit=PER_HOP_EDGE_LIMIT,
        )
        if len(batch) >= PER_HOP_EDGE_LIMIT:
            truncated += 1
        collected.extend(batch)
        frontier_names, frontier_files = _advance_incoming_frontier(batch, visited_nodes)
    return tuple(collected), truncated


def _collect_seeds(
    clean_target: str,
    matched_syms: tuple[SymbolChunk, ...],
    has_file_match: bool,
) -> tuple[list[str], list[str]]:
    names: list[str] = []
    files: list[str] = []
    if has_file_match:
        files.append(clean_zoom_path_arg(clean_target))
    for sym in matched_syms:
        names.append(sym.name)
        names.append(sym.qualified_name)
        if not has_file_match and sym.symbol_id == clean_target:
            files.append(sym.file_path)
    if not names:
        names.append(clean_target)
    return list(dict.fromkeys(names)), list(dict.fromkeys(files))


def _advance_outgoing_frontier(
    edges: tuple[DependencyEdge, ...],
    visited: set[str],
) -> tuple[list[str], list[str]]:
    next_files: list[str] = []
    next_names: list[str] = []
    for edge in edges:
        if edge.target_file and edge.target_file not in visited:
            visited.add(edge.target_file)
            next_files.append(edge.target_file)
        if edge.target_name not in visited:
            visited.add(edge.target_name)
            next_names.append(edge.target_name)
    return next_files[:20], next_names[:20]


def _advance_incoming_frontier(
    edges: tuple[DependencyEdge, ...],
    visited: set[str],
) -> tuple[list[str], list[str]]:
    next_names: list[str] = []
    next_files: list[str] = []
    for edge in edges:
        if (
            edge.source_symbol
            and edge.source_symbol not in visited
            and edge.source_symbol != "<module>"
        ):
            visited.add(edge.source_symbol)
            next_names.append(edge.source_symbol)
        if not edge.source_symbol and edge.source_file not in visited:
            visited.add(edge.source_file)
            next_files.append(edge.source_file)
    return next_names[:20], next_files[:20]
