"""Bounded SQLite symbol, graph-edge, and line-overlap queries for Zoom 4, 5, and 8."""

import sqlite3
from collections.abc import Sequence

from magallan.adapters.storage.sqlite_fts import SYMBOL_SELECT_COLUMNS, _row_to_symbol_chunk
from magallan.domain.contracts import DependencyEdge, EdgeKind, ResolutionStatus, SymbolChunk


def row_to_dependency_edge(row: tuple[object, ...]) -> DependencyEdge:
    """Convert one SQLite edges row into a validated DependencyEdge contract."""
    return DependencyEdge(
        source_file=str(row[0]),
        source_symbol=str(row[1]),
        target_name=str(row[2]),
        target_file=str(row[3]) if row[3] is not None else None,
        kind=EdgeKind(str(row[4])),
        line_number=int(str(row[5])),
        resolution_status=ResolutionStatus(str(row[6])),
        confidence=float(str(row[7])),
    )


def fetch_cross_boundary_edges(
    connection: sqlite3.Connection,
    clean_folder: str,
    prefix_like: str,
) -> tuple[tuple[DependencyEdge, ...], tuple[DependencyEdge, ...]]:
    """Fetch bounded incoming and outgoing edges crossing a folder boundary."""
    in_sql = (
        "SELECT source_file, source_symbol, target_name, target_file, kind, line_number, "
        "resolution_status, confidence FROM edges "
        "WHERE (target_file = ? OR target_file LIKE ?) "
        "AND NOT (source_file = ? OR source_file LIKE ?) "
        "ORDER BY line_number, edge_id LIMIT 12"
    )
    out_sql = (
        "SELECT source_file, source_symbol, target_name, target_file, kind, line_number, "
        "resolution_status, confidence FROM edges "
        "WHERE (source_file = ? OR source_file LIKE ?) "
        "AND (target_file IS NULL OR (target_file != ? AND target_file NOT LIKE ?)) "
        "ORDER BY line_number, edge_id LIMIT 12"
    )
    in_rows = connection.execute(
        in_sql, (clean_folder, prefix_like, clean_folder, prefix_like)
    ).fetchall()
    out_rows = connection.execute(
        out_sql, (clean_folder, prefix_like, clean_folder, prefix_like)
    ).fetchall()
    return (
        tuple(row_to_dependency_edge(r) for r in in_rows),
        tuple(row_to_dependency_edge(r) for r in out_rows),
    )


def query_symbol_candidates(
    connection: sqlite3.Connection,
    identifier: str,
    *,
    limit: int = 25,
) -> tuple[SymbolChunk, ...]:
    """Resolve candidate symbols prioritizing exact symbol_id, qualified_name, then name."""
    clean = identifier.strip()
    if not clean:
        return ()
    queries = (
        (
            f"SELECT {SYMBOL_SELECT_COLUMNS} FROM symbols WHERE symbol_id = ? LIMIT ?",
            (clean, limit),
        ),
        (
            f"SELECT {SYMBOL_SELECT_COLUMNS} FROM symbols WHERE qualified_name = ? "
            "ORDER BY file_path, start_line LIMIT ?",
            (clean, limit),
        ),
        (
            f"SELECT {SYMBOL_SELECT_COLUMNS} FROM symbols WHERE name = ? "
            "ORDER BY file_path, start_line LIMIT ?",
            (clean, limit),
        ),
    )
    collected: list[SymbolChunk] = []
    seen_ids: set[str] = set()
    for sql, args in queries:
        for row in connection.execute(sql, args).fetchall():
            chunk = _row_to_symbol_chunk(row)
            if chunk.symbol_id in seen_ids:
                continue
            seen_ids.add(chunk.symbol_id)
            collected.append(chunk)
            if len(collected) >= limit:
                return tuple(collected)
    return tuple(collected)


def query_symbol_parts(
    connection: sqlite3.Connection,
    base_symbol_id: str,
) -> tuple[SymbolChunk, ...]:
    """Fetch ordered sub-blocks (#part_1..N) belonging to a giant split symbol."""
    clean = base_symbol_id.strip()
    if not clean:
        return ()
    rows = connection.execute(
        f"SELECT {SYMBOL_SELECT_COLUMNS} FROM symbols "
        "WHERE parent_symbol_id = ? OR symbol_id = ? OR symbol_id LIKE ? "
        "ORDER BY COALESCE(part_index, 0) ASC, start_line ASC",
        (clean, clean, f"{clean}#part_%"),
    ).fetchall()
    chunks = [_row_to_symbol_chunk(row) for row in rows]
    part_only = [
        chunk for chunk in chunks if chunk.parent_symbol_id == clean or "#part_" in chunk.symbol_id
    ]
    return tuple(part_only) if part_only else tuple(chunks)


def query_outgoing_edges(
    connection: sqlite3.Connection,
    *,
    source_files: Sequence[str] = (),
    source_symbols: Sequence[str] = (),
    limit: int = 100,
) -> tuple[DependencyEdge, ...]:
    """Fetch bounded outgoing DependencyEdges from source files or source symbols."""
    clauses: list[str] = []
    args: list[object] = []
    if source_files:
        placeholders = ", ".join("?" for _ in source_files)
        clauses.append(f"source_file IN ({placeholders})")
        args.extend(source_files)
    if source_symbols:
        placeholders = ", ".join("?" for _ in source_symbols)
        clauses.append(f"source_symbol IN ({placeholders})")
        args.extend(source_symbols)
    if not clauses:
        return ()
    args.append(limit)
    sql = (
        "SELECT source_file, source_symbol, target_name, target_file, kind, line_number, "
        "resolution_status, confidence FROM edges "
        f"WHERE ({' OR '.join(clauses)}) ORDER BY line_number, edge_id LIMIT ?"
    )
    return tuple(row_to_dependency_edge(row) for row in connection.execute(sql, args).fetchall())


def query_incoming_edges(
    connection: sqlite3.Connection,
    *,
    target_names: Sequence[str] = (),
    target_files: Sequence[str] = (),
    limit: int = 100,
) -> tuple[DependencyEdge, ...]:
    """Fetch bounded incoming DependencyEdges pointing to target names or files."""
    clauses: list[str] = []
    args: list[object] = []
    if target_names:
        placeholders = ", ".join("?" for _ in target_names)
        clauses.append(f"target_name IN ({placeholders})")
        args.extend(target_names)
    if target_files:
        placeholders = ", ".join("?" for _ in target_files)
        clauses.append(f"target_file IN ({placeholders})")
        args.extend(target_files)
    if not clauses:
        return ()
    args.append(limit)
    sql = (
        "SELECT source_file, source_symbol, target_name, target_file, kind, line_number, "
        "resolution_status, confidence FROM edges "
        f"WHERE ({' OR '.join(clauses)}) ORDER BY source_file, line_number, edge_id LIMIT ?"
    )
    return tuple(row_to_dependency_edge(row) for row in connection.execute(sql, args).fetchall())


def query_edges_by_kind(
    connection: sqlite3.Connection,
    *,
    kinds: Sequence[EdgeKind],
    target_names: Sequence[str] = (),
    target_files: Sequence[str] = (),
    limit: int = 100,
) -> tuple[DependencyEdge, ...]:
    """Fetch bounded edges filtered by EdgeKind (e.g., INHERITS / IMPLEMENTS) and targets."""
    if not kinds or (not target_names and not target_files):
        return ()
    kind_placeholders = ", ".join("?" for _ in kinds)
    args: list[object] = [kind.value for kind in kinds]
    target_clauses: list[str] = []
    if target_names:
        placeholders = ", ".join("?" for _ in target_names)
        target_clauses.append(f"target_name IN ({placeholders})")
        args.extend(target_names)
    if target_files:
        placeholders = ", ".join("?" for _ in target_files)
        target_clauses.append(f"target_file IN ({placeholders})")
        args.extend(target_files)
    args.append(limit)
    sql = (
        "SELECT source_file, source_symbol, target_name, target_file, kind, line_number, "
        f"resolution_status, confidence FROM edges WHERE kind IN ({kind_placeholders}) "
        f"AND ({' OR '.join(target_clauses)}) ORDER BY source_file, line_number LIMIT ?"
    )
    return tuple(row_to_dependency_edge(row) for row in connection.execute(sql, args).fetchall())


def query_symbols_at_lines(
    connection: sqlite3.Connection,
    file_path: str,
    line_spans: Sequence[tuple[int, int]],
    *,
    limit: int = 25,
) -> tuple[SymbolChunk, ...]:
    """Return indexed SymbolChunks overlapping any modified 1-based line span in file_path."""
    if not line_spans:
        return ()
    overlap_clauses = ["(end_line >= ? AND start_line <= ?)" for _ in line_spans]
    args: list[object] = [file_path]
    for span_start, span_end in line_spans:
        args.extend((span_start, span_end))
    args.append(limit)
    sql = (
        f"SELECT {SYMBOL_SELECT_COLUMNS} FROM symbols WHERE file_path = ? "
        f"AND ({' OR '.join(overlap_clauses)}) ORDER BY start_line ASC, symbol_id ASC LIMIT ?"
    )
    return tuple(_row_to_symbol_chunk(row) for row in connection.execute(sql, args).fetchall())
