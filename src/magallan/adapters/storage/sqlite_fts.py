"""Contentless FTS5 index maintenance, dual-column BM25 search, and exact line lookup."""

import sqlite3
from collections.abc import Iterable, Sequence
from datetime import datetime

from magallan.domain.contracts import (
    CodeLocation,
    FileSkeleton,
    FtsSkeletonHit,
    FtsSymbolHit,
    SymbolChunk,
    SymbolKind,
    require_strict_int,
)
from magallan.domain.indexing import (
    FtsQueryPlan,
    build_fts_query_plan,
    extract_skeleton_line_hits,
    extract_symbol_line_hits,
    format_skeleton_fts_fields,
    format_symbol_fts_fields,
)

SQL_VARIABLE_CHUNK = 400
SYMBOL_BM25_WEIGHTS = (10.0, 5.0, 4.0, 1.5, 1.0)
SKELETON_BM25_WEIGHTS = (6.0, 2.0, 1.0)
SYMBOL_BM25_EXPR = f"bm25(symbols_fts, {', '.join(str(weight) for weight in SYMBOL_BM25_WEIGHTS)})"
SKELETON_BM25_EXPR = (
    f"bm25(skeletons_fts, {', '.join(str(weight) for weight in SKELETON_BM25_WEIGHTS)})"
)
LOCATIONS_OVERFETCH_FACTOR = 2
MIN_LOCATION_CANDIDATES = 40
SYMBOL_SELECT_COLUMNS = (
    "symbol_id, symbol_key, file_path, language, kind, name, qualified_name, "
    "signature, docstring, body, start_line, end_line, content_hash, token_count, "
    "parent_symbol_id, part_index, part_count, is_partial"
)


def _chunked_values(values: Iterable[str], chunk_size: int = SQL_VARIABLE_CHUNK) -> list[list[str]]:
    batch: list[str] = []
    batches: list[list[str]] = []
    for entry in values:
        batch.append(entry)
        if len(batch) >= chunk_size:
            batches.append(batch)
            batch = []
    if batch:
        batches.append(batch)
    return batches


def _row_to_symbol_chunk(row: tuple[object, ...]) -> SymbolChunk:
    return SymbolChunk(
        symbol_id=str(row[0]),
        symbol_key=str(row[1]),
        file_path=str(row[2]),
        language=str(row[3]),
        kind=SymbolKind(str(row[4])),
        name=str(row[5]),
        qualified_name=str(row[6]),
        signature=str(row[7]),
        docstring=str(row[8]),
        body=str(row[9]),
        start_line=int(str(row[10])),
        end_line=int(str(row[11])),
        content_hash=str(row[12]),
        token_count=int(str(row[13])),
        parent_symbol_id=str(row[14]) if row[14] is not None else None,
        part_index=int(str(row[15])) if row[15] is not None else None,
        part_count=int(str(row[16])) if row[16] is not None else None,
        is_partial=bool(row[17]),
    )


def fetch_symbols_by_ids(
    connection: sqlite3.Connection,
    symbol_ids: Sequence[str],
) -> dict[str, SymbolChunk]:
    """Batch-fetch indexed SymbolChunks keyed by symbol_id, ignoring stale absent IDs."""
    unique_ids = list(dict.fromkeys(sym_id.strip() for sym_id in symbol_ids if sym_id.strip()))
    if not unique_ids:
        return {}
    found_by_id: dict[str, SymbolChunk] = {}
    for id_batch in _chunked_values(unique_ids):
        placeholders = ", ".join("?" for _ in id_batch)
        rows = connection.execute(
            f"SELECT {SYMBOL_SELECT_COLUMNS} FROM symbols WHERE symbol_id IN ({placeholders})",
            id_batch,
        ).fetchall()
        for row in rows:
            chunk = _row_to_symbol_chunk(row)
            found_by_id[chunk.symbol_id] = chunk
    return found_by_id


def delete_file_fts(connection: sqlite3.Connection, file_path: str) -> None:
    """Remove all FTS5 entries owned by one file before deleting its SQLite rows."""
    file_row = connection.execute(
        "SELECT rowid FROM files WHERE file_path = ?",
        (file_path,),
    ).fetchone()
    if file_row is not None:
        connection.execute("DELETE FROM skeletons_fts WHERE rowid = ?", (int(file_row[0]),))
    symbol_rows = connection.execute(
        "SELECT rowid FROM symbols WHERE file_path = ?",
        (file_path,),
    ).fetchall()
    if symbol_rows:
        connection.executemany(
            "DELETE FROM symbols_fts WHERE rowid = ?",
            [(int(row[0]),) for row in symbol_rows],
        )


def delete_symbols_fts_by_ids(connection: sqlite3.Connection, symbol_ids: Iterable[str]) -> None:
    """Remove FTS5 entries matching any existing symbol_id values before mutation."""
    for id_batch in _chunked_values(symbol_ids):
        placeholders = ", ".join("?" for _ in id_batch)
        rows = connection.execute(
            f"SELECT rowid FROM symbols WHERE symbol_id IN ({placeholders})",
            id_batch,
        ).fetchall()
        if rows:
            connection.executemany(
                "DELETE FROM symbols_fts WHERE rowid = ?",
                [(int(row[0]),) for row in rows],
            )


def sync_skeleton_fts(connection: sqlite3.Connection, skeleton: FileSkeleton) -> None:
    """Replace the FTS5 skeleton index entry for one persisted FileSkeleton."""
    row = connection.execute(
        "SELECT rowid FROM files WHERE file_path = ?",
        (skeleton.file_path,),
    ).fetchone()
    if row is None:
        return
    file_rowid = int(row[0])
    connection.execute("DELETE FROM skeletons_fts WHERE rowid = ?", (file_rowid,))
    file_path_text, skeleton_text, split_tokens = format_skeleton_fts_fields(skeleton)
    connection.execute(
        "INSERT INTO skeletons_fts (rowid, file_path, skeleton_text, split_tokens) "
        "VALUES (?, ?, ?, ?)",
        (file_rowid, file_path_text, skeleton_text, split_tokens),
    )


def sync_symbols_fts(
    connection: sqlite3.Connection,
    symbols: tuple[SymbolChunk, ...],
) -> None:
    """Insert fresh FTS5 entries matching the newly stored symbol rowids."""
    if not symbols:
        return
    symbol_map = {symbol.symbol_id: symbol for symbol in symbols}
    fts_rows: list[tuple[int, str, str, str, str, str]] = []
    for id_batch in _chunked_values(symbol_map.keys()):
        placeholders = ", ".join("?" for _ in id_batch)
        rows = connection.execute(
            f"SELECT rowid, symbol_id FROM symbols WHERE symbol_id IN ({placeholders})",
            id_batch,
        ).fetchall()
        for rowid_value, sym_id_raw in rows:
            symbol = symbol_map[str(sym_id_raw)]
            qname, fpath, signature, raw_text, split_tokens = format_symbol_fts_fields(symbol)
            fts_rows.append((int(rowid_value), qname, fpath, signature, raw_text, split_tokens))
    if fts_rows:
        connection.executemany(
            "INSERT INTO symbols_fts "
            "(rowid, qualified_name, file_path, signature, raw_text, split_tokens) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            fts_rows,
        )


def _row_to_symbol_hit(row: tuple[object, ...], score_cap: float | None = None) -> FtsSymbolHit:
    raw_score = max(0.0, -float(str(row[18])))
    score = raw_score
    if score_cap is not None:
        score = score_cap * (raw_score / (raw_score + 1.0)) if raw_score > 0.0 else 0.0
    return FtsSymbolHit(symbol=_row_to_symbol_chunk(row), bm25_score=score)


def _fetch_symbol_fts_rows(
    connection: sqlite3.Connection,
    match_expr: str,
    limit: int,
) -> list[tuple[object, ...]]:
    sql = (
        "SELECT s.symbol_id, s.symbol_key, s.file_path, s.language, s.kind, s.name, "
        "s.qualified_name, s.signature, s.docstring, s.body, s.start_line, s.end_line, "
        "s.content_hash, s.token_count, s.parent_symbol_id, s.part_index, s.part_count, "
        f"s.is_partial, {SYMBOL_BM25_EXPR} AS rank_score "
        "FROM symbols_fts JOIN symbols AS s ON s.rowid = symbols_fts.rowid "
        "WHERE symbols_fts MATCH ? "
        "ORDER BY rank_score ASC, s.file_path ASC, s.start_line ASC, s.symbol_id ASC "
        "LIMIT ?"
    )
    return connection.execute(sql, (match_expr, limit)).fetchall()


def query_symbols_fts(
    connection: sqlite3.Connection,
    raw_query: str,
    limit: int = 20,
) -> tuple[FtsSymbolHit, ...]:
    """Run strict-AND then ranked-OR FTS5 search across indexed SymbolChunk rows."""
    checked_limit = require_strict_int(limit, "limit", minimum=1)
    plan: FtsQueryPlan | None = build_fts_query_plan(raw_query)
    if plan is None:
        return ()
    strict_rows = _fetch_symbol_fts_rows(connection, plan.strict_match, checked_limit)
    hits = [_row_to_symbol_hit(row) for row in strict_rows]
    seen_ids = {hit.symbol.symbol_id for hit in hits}
    if len(hits) < checked_limit and plan.broad_match != plan.strict_match:
        strict_cap = min((hit.bm25_score for hit in hits), default=None)
        fetch_count = checked_limit + len(seen_ids)
        broad_rows = _fetch_symbol_fts_rows(connection, plan.broad_match, fetch_count)
        for row in broad_rows:
            if str(row[0]) in seen_ids:
                continue
            hits.append(_row_to_symbol_hit(row, score_cap=strict_cap))
            seen_ids.add(str(row[0]))
            if len(hits) >= checked_limit:
                break
    return tuple(hits)


def _row_to_skeleton_hit(
    row: tuple[object, ...],
    score_cap: float | None = None,
) -> FtsSkeletonHit:
    raw_score = max(0.0, -float(str(row[7])))
    score = raw_score
    if score_cap is not None:
        score = score_cap * (raw_score / (raw_score + 1.0)) if raw_score > 0.0 else 0.0
    skeleton = FileSkeleton(
        file_path=str(row[0]),
        language=str(row[1]),
        file_hash=str(row[2]),
        skeleton_text=str(row[3]),
        token_count=int(str(row[4])),
        line_count=int(str(row[5])),
        indexed_at=datetime.fromisoformat(str(row[6])),
    )
    return FtsSkeletonHit(file_skeleton=skeleton, bm25_score=score)


def _fetch_skeleton_fts_rows(
    connection: sqlite3.Connection,
    match_expr: str,
    limit: int,
) -> list[tuple[object, ...]]:
    sql = (
        "SELECT f.file_path, f.language, f.file_hash, f.skeleton_text, f.token_count, "
        f"f.line_count, f.indexed_at, {SKELETON_BM25_EXPR} AS rank_score "
        "FROM skeletons_fts JOIN files AS f ON f.rowid = skeletons_fts.rowid "
        "WHERE skeletons_fts MATCH ? "
        "ORDER BY rank_score ASC, f.file_path ASC LIMIT ?"
    )
    return connection.execute(sql, (match_expr, limit)).fetchall()


def query_skeletons_fts(
    connection: sqlite3.Connection,
    raw_query: str,
    limit: int = 20,
) -> tuple[FtsSkeletonHit, ...]:
    """Run strict-AND then ranked-OR FTS5 search across collapsed FileSkeleton rows."""
    checked_limit = require_strict_int(limit, "limit", minimum=1)
    plan: FtsQueryPlan | None = build_fts_query_plan(raw_query)
    if plan is None:
        return ()
    strict_rows = _fetch_skeleton_fts_rows(connection, plan.strict_match, checked_limit)
    hits = [_row_to_skeleton_hit(row) for row in strict_rows]
    seen_paths = {hit.file_skeleton.file_path for hit in hits}
    if len(hits) < checked_limit and plan.broad_match != plan.strict_match:
        strict_cap = min((hit.bm25_score for hit in hits), default=None)
        fetch_count = checked_limit + len(seen_paths)
        broad_rows = _fetch_skeleton_fts_rows(connection, plan.broad_match, fetch_count)
        for row in broad_rows:
            if str(row[0]) in seen_paths:
                continue
            hits.append(_row_to_skeleton_hit(row, score_cap=strict_cap))
            seen_paths.add(str(row[0]))
            if len(hits) >= checked_limit:
                break
    return tuple(hits)


def query_code_locations(
    connection: sqlite3.Connection,
    raw_query: str,
    limit: int = 50,
) -> tuple[CodeLocation, ...]:
    """Locate exact file_path:line matches across symbols and skeletons using FTS5."""
    checked_limit = require_strict_int(limit, "limit", minimum=1)
    plan: FtsQueryPlan | None = build_fts_query_plan(raw_query)
    if plan is None:
        return ()
    candidate_limit = max(MIN_LOCATION_CANDIDATES, checked_limit * LOCATIONS_OVERFETCH_FACTOR)
    symbol_hits = query_symbols_fts(connection, raw_query, candidate_limit)
    skeleton_hits = query_skeletons_fts(connection, raw_query, candidate_limit)
    seen_coords: set[tuple[str, int]] = set()
    locations: list[CodeLocation] = []
    for symbol_hit in symbol_hits:
        locations.extend(
            extract_symbol_line_hits(
                symbol_hit.symbol, plan.search_terms, symbol_hit.bm25_score, seen_coords
            )
        )
    for skel_hit in skeleton_hits:
        locations.extend(
            extract_skeleton_line_hits(
                skel_hit.file_skeleton, plan.search_terms, skel_hit.bm25_score, seen_coords
            )
        )
    locations.sort(key=lambda loc: (-loc.score, loc.file_path, loc.line_number))
    return tuple(locations[:checked_limit])
