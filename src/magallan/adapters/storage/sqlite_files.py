"""Transactional file diff, upsert, delete, and read helpers for SqliteIndexStore."""

import sqlite3
from datetime import datetime

from magallan.adapters.storage.schema import META_LAST_SYNCED_AT_KEY
from magallan.adapters.storage.sqlite_fts import (
    delete_file_fts,
    delete_symbols_fts_by_ids,
    sync_skeleton_fts,
    sync_symbols_fts,
)
from magallan.adapters.storage.sqlite_vectors import (
    delete_file_vectors,
    delete_symbol_vectors_by_ids,
)
from magallan.domain.contracts import (
    DependencyEdge,
    EdgeKind,
    FileSkeleton,
    FileSyncResult,
    ParsedFile,
    ResolutionStatus,
    SymbolChunk,
    SymbolKind,
    canonical_repo_path,
)
from magallan.domain.indexing import FileSyncPlan, StoredSymbolSnapshot, plan_file_sync


def load_file_sync_state(
    connection: sqlite3.Connection,
    file_path: str,
) -> tuple[str | None, tuple[StoredSymbolSnapshot, ...]]:
    """Load existing file_hash and stored symbol snapshots for one tracked path."""
    file_row = connection.execute(
        "SELECT file_hash FROM files WHERE file_path = ?",
        (file_path,),
    ).fetchone()
    if file_row is None:
        return None, ()
    symbol_rows = connection.execute(
        "SELECT symbol_id, symbol_key, start_line, end_line, content_hash, "
        "parent_symbol_id, part_index, part_count, is_partial, is_embedded "
        "FROM symbols WHERE file_path = ? ORDER BY start_line, symbol_id",
        (file_path,),
    ).fetchall()
    snapshots = tuple(
        StoredSymbolSnapshot(
            symbol_id=str(row[0]),
            symbol_key=str(row[1]),
            start_line=int(row[2]),
            end_line=int(row[3]),
            content_hash=str(row[4]),
            parent_symbol_id=str(row[5]) if row[5] is not None else None,
            part_index=int(row[6]) if row[6] is not None else None,
            part_count=int(row[7]) if row[7] is not None else None,
            is_partial=bool(row[8]),
            is_embedded=bool(row[9]),
        )
        for row in symbol_rows
    )
    return str(file_row[0]), snapshots


def _apply_symbol_diff(connection: sqlite3.Connection, sync_plan: FileSyncPlan) -> None:
    if sync_plan.deleted_symbol_ids:
        delete_symbol_vectors_by_ids(connection, sync_plan.deleted_symbol_ids)
        delete_symbols_fts_by_ids(connection, sync_plan.deleted_symbol_ids)
        connection.executemany(
            "DELETE FROM symbols WHERE symbol_id = ?",
            [(symbol_id,) for symbol_id in sync_plan.deleted_symbol_ids],
        )
    if sync_plan.shifted_symbols:
        connection.executemany(
            "UPDATE symbols SET start_line = ?, end_line = ?, parent_symbol_id = ?, "
            "part_index = ?, part_count = ?, is_partial = ? WHERE symbol_id = ?",
            [
                (
                    patch.start_line,
                    patch.end_line,
                    patch.parent_symbol_id,
                    patch.part_index,
                    patch.part_count,
                    int(patch.is_partial),
                    patch.symbol_id,
                )
                for patch in sync_plan.shifted_symbols
            ],
        )
    if sync_plan.upserted_symbols:
        upserted_ids = [symbol.symbol_id for symbol in sync_plan.upserted_symbols]
        delete_symbol_vectors_by_ids(connection, upserted_ids)
        delete_symbols_fts_by_ids(connection, upserted_ids)
        connection.executemany(
            "INSERT OR REPLACE INTO symbols ("
            "symbol_id, symbol_key, file_path, language, kind, name, qualified_name, "
            "signature, docstring, body, start_line, end_line, content_hash, token_count, "
            "parent_symbol_id, part_index, part_count, is_partial, is_embedded"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
            [
                (
                    symbol.symbol_id,
                    symbol.symbol_key,
                    symbol.file_path,
                    symbol.language,
                    symbol.kind.value,
                    symbol.name,
                    symbol.qualified_name,
                    symbol.signature,
                    symbol.docstring,
                    symbol.body,
                    symbol.start_line,
                    symbol.end_line,
                    symbol.content_hash,
                    symbol.token_count,
                    symbol.parent_symbol_id,
                    symbol.part_index,
                    symbol.part_count,
                    int(symbol.is_partial),
                )
                for symbol in sync_plan.upserted_symbols
            ],
        )
        sync_symbols_fts(connection, sync_plan.upserted_symbols)


def _replace_file_edges(
    connection: sqlite3.Connection,
    file_path: str,
    edges: tuple[DependencyEdge, ...],
) -> None:
    connection.execute("DELETE FROM edges WHERE source_file = ?", (file_path,))
    if not edges:
        return
    connection.executemany(
        "INSERT INTO edges (source_file, source_symbol, target_name, target_file, "
        "kind, line_number, resolution_status, confidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                edge.source_file,
                edge.source_symbol,
                edge.target_name,
                edge.target_file,
                edge.kind.value,
                edge.line_number,
                (
                    edge.resolution_status.value
                    if edge.resolution_status is not None
                    else ResolutionStatus.EXTERNAL.value
                ),
                edge.confidence,
            )
            for edge in edges
        ],
    )


def _upsert_file_row(
    connection: sqlite3.Connection,
    parsed_file: ParsedFile,
    phase_status: int,
) -> None:
    skeleton = parsed_file.file_skeleton
    connection.execute(
        "INSERT INTO files (file_path, canonical_path, language, file_hash, skeleton_text, "
        "token_count, line_count, indexed_at, parse_errors, is_partial, diagnostics_json, "
        "phase_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(file_path) DO UPDATE SET canonical_path = excluded.canonical_path, "
        "language = excluded.language, file_hash = excluded.file_hash, "
        "skeleton_text = excluded.skeleton_text, token_count = excluded.token_count, "
        "line_count = excluded.line_count, indexed_at = excluded.indexed_at, "
        "parse_errors = excluded.parse_errors, is_partial = excluded.is_partial, "
        "diagnostics_json = excluded.diagnostics_json, phase_status = excluded.phase_status",
        (
            skeleton.file_path,
            canonical_repo_path(skeleton.file_path),
            skeleton.language,
            skeleton.file_hash,
            skeleton.skeleton_text,
            skeleton.token_count,
            skeleton.line_count,
            skeleton.indexed_at.isoformat(),
            parsed_file.parse_errors,
            int(parsed_file.is_partial),
            parsed_file.diagnostics.model_dump_json(),
            phase_status,
        ),
    )
    sync_skeleton_fts(connection, skeleton)


def apply_parsed_file_ops(
    connection: sqlite3.Connection,
    parsed_file: ParsedFile,
) -> FileSyncResult:
    """Apply line-shift diff, edge replacement, FTS5 sync, and vector cleanup in open tx."""
    skeleton = parsed_file.file_skeleton
    file_path = skeleton.file_path
    canon_path = canonical_repo_path(file_path)
    stale_rows = connection.execute(
        "SELECT file_path FROM files WHERE canonical_path = ? AND file_path != ?",
        (canon_path, file_path),
    ).fetchall()
    for (stale_path,) in stale_rows:
        delete_file_vectors(connection, str(stale_path))
        delete_file_fts(connection, str(stale_path))
        connection.execute("DELETE FROM files WHERE file_path = ?", (str(stale_path),))
    existing_hash, stored_snaps = load_file_sync_state(connection, file_path)
    sync_plan = plan_file_sync(existing_hash, stored_snaps, parsed_file)
    if sync_plan.file_unchanged:
        return FileSyncResult(
            file_path=file_path,
            was_unchanged=True,
            unchanged_count=len(sync_plan.unchanged_symbol_ids),
            shifted_count=0,
            upserted_count=0,
            deleted_count=0,
            embedding_queue_ids=sync_plan.embedding_queue_ids,
        )
    phase_status = 1 if sync_plan.embedding_queue_ids else 2
    _upsert_file_row(connection, parsed_file, phase_status)
    _apply_symbol_diff(connection, sync_plan)
    _replace_file_edges(connection, file_path, parsed_file.edges)
    connection.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (META_LAST_SYNCED_AT_KEY, skeleton.indexed_at.isoformat()),
    )
    return FileSyncResult(
        file_path=file_path,
        was_unchanged=False,
        unchanged_count=len(sync_plan.unchanged_symbol_ids),
        shifted_count=len(sync_plan.shifted_symbols),
        upserted_count=len(sync_plan.upserted_symbols),
        deleted_count=len(sync_plan.deleted_symbol_ids),
        embedding_queue_ids=sync_plan.embedding_queue_ids,
    )


def upsert_parsed_file_tx(
    connection: sqlite3.Connection,
    parsed_file: ParsedFile,
) -> FileSyncResult:
    """Apply line-shift diff, edge replacement, FTS5 sync, and vector cleanup atomically."""
    with connection:
        return apply_parsed_file_ops(connection, parsed_file)


def delete_file_tx(connection: sqlite3.Connection, file_path: str) -> bool:
    """Remove a file, its FTS5 and vector entries, and cascade-delete symbols and edges."""
    with connection:
        delete_file_vectors(connection, file_path)
        delete_file_fts(connection, file_path)
        cursor = connection.execute("DELETE FROM files WHERE file_path = ?", (file_path,))
        return cursor.rowcount > 0


def fetch_file_skeleton(connection: sqlite3.Connection, file_path: str) -> FileSkeleton | None:
    """Reconstruct a FileSkeleton contract for one stored path, or None if missing."""
    row = connection.execute(
        "SELECT file_path, language, file_hash, skeleton_text, token_count, line_count, "
        "indexed_at FROM files WHERE file_path = ?",
        (file_path,),
    ).fetchone()
    if row is None:
        return None
    return FileSkeleton(
        file_path=str(row[0]),
        language=str(row[1]),
        file_hash=str(row[2]),
        skeleton_text=str(row[3]),
        token_count=int(row[4]),
        line_count=int(row[5]),
        indexed_at=datetime.fromisoformat(str(row[6])),
    )


def fetch_file_symbols(
    connection: sqlite3.Connection,
    file_path: str,
) -> tuple[SymbolChunk, ...]:
    """Reconstruct ordered SymbolChunk contracts belonging to one stored file."""
    rows = connection.execute(
        "SELECT symbol_id, symbol_key, file_path, language, kind, name, qualified_name, "
        "signature, docstring, body, start_line, end_line, content_hash, token_count, "
        "parent_symbol_id, part_index, part_count, is_partial "
        "FROM symbols WHERE file_path = ? ORDER BY start_line, symbol_id",
        (file_path,),
    ).fetchall()
    return tuple(
        SymbolChunk(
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
            start_line=int(row[10]),
            end_line=int(row[11]),
            content_hash=str(row[12]),
            token_count=int(row[13]),
            parent_symbol_id=str(row[14]) if row[14] is not None else None,
            part_index=int(row[15]) if row[15] is not None else None,
            part_count=int(row[16]) if row[16] is not None else None,
            is_partial=bool(row[17]),
        )
        for row in rows
    )


def fetch_file_edges(
    connection: sqlite3.Connection,
    file_path: str,
) -> tuple[DependencyEdge, ...]:
    """Reconstruct ordered DependencyEdge contracts emitted from one stored file."""
    rows = connection.execute(
        "SELECT source_file, source_symbol, target_name, target_file, kind, "
        "line_number, resolution_status, confidence "
        "FROM edges WHERE source_file = ? ORDER BY line_number, edge_id",
        (file_path,),
    ).fetchall()
    return tuple(
        DependencyEdge(
            source_file=str(row[0]),
            source_symbol=str(row[1]),
            target_name=str(row[2]),
            target_file=str(row[3]) if row[3] is not None else None,
            kind=EdgeKind(str(row[4])),
            line_number=int(row[5]),
            resolution_status=ResolutionStatus(str(row[6])),
            confidence=float(row[7]),
        )
        for row in rows
    )


def fetch_indexed_files(connection: sqlite3.Connection) -> frozenset[str]:
    """Return all file paths currently stored inside the files table."""
    rows = connection.execute("SELECT file_path FROM files").fetchall()
    return frozenset(str(row[0]) for row in rows)
