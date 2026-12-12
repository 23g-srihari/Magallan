"""Two-pass bit + int8 vector maintenance and cosine rescoring helpers for SQLite."""

import sqlite3
from collections.abc import Iterable, Sequence

from magallan.adapters.storage.sqlite_fts import SQL_VARIABLE_CHUNK
from magallan.config import MagallanSettings
from magallan.domain.contracts import (
    QuantizedVectorPair,
    SymbolVectorInput,
    VectorSearchHit,
    require_strict_int,
)
from magallan.domain.retrieval import clamp_cosine_similarity, quantize_float_vector
from magallan.errors import StorageError


def _chunked_values(
    values: Iterable[str],
    chunk_size: int = SQL_VARIABLE_CHUNK,
) -> list[list[str]]:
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


def _chunked_rowids(
    rowids: Iterable[int],
    chunk_size: int = SQL_VARIABLE_CHUNK,
) -> list[list[int]]:
    batch: list[int] = []
    batches: list[list[int]] = []
    for rowid_num in rowids:
        batch.append(rowid_num)
        if len(batch) >= chunk_size:
            batches.append(batch)
            batch = []
    if batch:
        batches.append(batch)
    return batches


def _refresh_file_phase_statuses(connection: sqlite3.Connection, file_paths: Iterable[str]) -> None:
    unique_paths = sorted(set(file_paths))
    for file_path in unique_paths:
        pending_row = connection.execute(
            "SELECT 1 FROM symbols WHERE file_path = ? AND is_embedded = 0 LIMIT 1",
            (file_path,),
        ).fetchone()
        next_status = 1 if pending_row is not None else 2
        connection.execute(
            "UPDATE files SET phase_status = ? WHERE file_path = ?",
            (next_status, file_path),
        )


def delete_file_vectors(connection: sqlite3.Connection, file_path: str) -> None:
    """Remove all vec0 and int8 entries owned by one file before deleting its symbols."""
    vec_rows = connection.execute(
        "SELECT sv.vec_rowid FROM symbol_vectors AS sv "
        "JOIN symbols AS s ON s.symbol_id = sv.symbol_id "
        "WHERE s.file_path = ?",
        (file_path,),
    ).fetchall()
    if not vec_rows:
        return
    rowid_tuples = [(int(row[0]),) for row in vec_rows]
    connection.executemany("DELETE FROM symbol_vectors_vec WHERE rowid = ?", rowid_tuples)
    connection.executemany("DELETE FROM symbol_vectors WHERE vec_rowid = ?", rowid_tuples)


def delete_symbol_vectors_by_ids(
    connection: sqlite3.Connection,
    symbol_ids: Iterable[str],
    *,
    reset_embedded_flag: bool = False,
) -> int:
    """Delete vec0 + int8 vector rows matching symbol_ids and optionally reset is_embedded."""
    deleted_total = 0
    affected_files: set[str] = set()
    for id_batch in _chunked_values(symbol_ids):
        placeholders = ", ".join("?" for _ in id_batch)
        vec_rows = connection.execute(
            f"SELECT sv.vec_rowid, s.file_path FROM symbol_vectors AS sv "
            f"JOIN symbols AS s ON s.symbol_id = sv.symbol_id "
            f"WHERE sv.symbol_id IN ({placeholders})",
            id_batch,
        ).fetchall()
        if vec_rows:
            rowid_tuples = [(int(row[0]),) for row in vec_rows]
            affected_files.update(str(row[1]) for row in vec_rows)
            connection.executemany("DELETE FROM symbol_vectors_vec WHERE rowid = ?", rowid_tuples)
            connection.executemany("DELETE FROM symbol_vectors WHERE vec_rowid = ?", rowid_tuples)
            deleted_total += len(rowid_tuples)
        if reset_embedded_flag:
            connection.execute(
                f"UPDATE symbols SET is_embedded = 0 WHERE symbol_id IN ({placeholders})",
                id_batch,
            )
    if reset_embedded_flag and affected_files:
        _refresh_file_phase_statuses(connection, affected_files)
    return deleted_total


def _quantize_input_batch(
    records: Sequence[SymbolVectorInput],
    embedding_dim: int,
) -> dict[str, QuantizedVectorPair]:
    quantized_map: dict[str, QuantizedVectorPair] = {}
    for record in records:
        quantized_map[record.symbol_id] = quantize_float_vector(record.values, embedding_dim)
    return quantized_map


def _fetch_existing_symbol_files(
    connection: sqlite3.Connection,
    symbol_ids: Iterable[str],
) -> dict[str, str]:
    found_map: dict[str, str] = {}
    for id_batch in _chunked_values(symbol_ids):
        placeholders = ", ".join("?" for _ in id_batch)
        rows = connection.execute(
            f"SELECT symbol_id, file_path FROM symbols WHERE symbol_id IN ({placeholders})",
            id_batch,
        ).fetchall()
        for sym_id_raw, path_raw in rows:
            found_map[str(sym_id_raw)] = str(path_raw)
    return found_map


def upsert_symbol_vectors_tx(
    connection: sqlite3.Connection,
    records: Sequence[SymbolVectorInput],
    settings: MagallanSettings,
) -> int:
    """Quantize and atomically upsert bit + int8 vectors for existing symbols."""
    if not records:
        return 0
    quantized_map = _quantize_input_batch(records, settings.embedding_dim)
    with connection:
        symbol_files = _fetch_existing_symbol_files(connection, quantized_map.keys())
        if not symbol_files:
            return 0
        existing_ids = tuple(symbol_files.keys())
        delete_symbol_vectors_by_ids(connection, existing_ids, reset_embedded_flag=False)
        for symbol_id in existing_ids:
            pair = quantized_map[symbol_id]
            cursor = connection.execute(
                "INSERT INTO symbol_vectors (symbol_id, int8_vector) VALUES (?, ?)",
                (symbol_id, pair.int8_vector),
            )
            vec_rowid = cursor.lastrowid
            if vec_rowid is None:
                raise StorageError(
                    f"SQLite did not return a vec_rowid for {symbol_id!r}.",
                    code="vector_insert_failed",
                    retryable=False,
                )
            connection.execute(
                "INSERT INTO symbol_vectors_vec (rowid, embedding) VALUES (?, vec_bit(?))",
                (int(vec_rowid), pair.bit_vector),
            )
        for id_batch in _chunked_values(existing_ids):
            placeholders = ", ".join("?" for _ in id_batch)
            connection.execute(
                f"UPDATE symbols SET is_embedded = 1 WHERE symbol_id IN ({placeholders})",
                id_batch,
            )
        _refresh_file_phase_statuses(connection, symbol_files.values())
    return len(existing_ids)


def _rescore_shortlist_int8(
    connection: sqlite3.Connection,
    hamming_by_rowid: dict[int, int],
    query_int8: bytes,
) -> list[VectorSearchHit]:
    hits: list[VectorSearchHit] = []
    seen_rowids: set[int] = set()
    for rowid_batch in _chunked_rowids(hamming_by_rowid.keys()):
        placeholders = ", ".join("?" for _ in rowid_batch)
        sql_params: list[object] = [query_int8, *rowid_batch]
        rows = connection.execute(
            f"SELECT vec_rowid, symbol_id, vec_distance_cosine(vec_int8(int8_vector), vec_int8(?)) "
            f"FROM symbol_vectors WHERE vec_rowid IN ({placeholders})",
            sql_params,
        ).fetchall()
        for rowid_raw, symbol_id_raw, distance_raw in rows:
            rowid_int = int(rowid_raw)
            seen_rowids.add(rowid_int)
            if distance_raw is None:
                raise StorageError(
                    f"Stored int8 vector for {symbol_id_raw!r} produced null cosine distance.",
                    code="corrupt_vector_index",
                    retryable=False,
                )
            similarity = clamp_cosine_similarity(float(distance_raw))
            hits.append(
                VectorSearchHit(
                    symbol_id=str(symbol_id_raw),
                    cosine_similarity=similarity,
                    hamming_distance=hamming_by_rowid[rowid_int],
                )
            )
    if len(seen_rowids) != len(hamming_by_rowid):
        raise StorageError(
            "vec0 index references missing symbol_vectors rows.",
            code="corrupt_vector_index",
            retryable=False,
        )
    return hits


def search_vectors_two_pass(
    connection: sqlite3.Connection,
    query_vector: Sequence[float],
    limit: int,
    settings: MagallanSettings,
) -> tuple[VectorSearchHit, ...]:
    """Run Pass-1 bit Hamming shortlist followed by Pass-2 exact int8 cosine rescoring."""
    checked_limit = require_strict_int(limit, "limit", minimum=1)
    query_pair = quantize_float_vector(query_vector, settings.embedding_dim)
    count_row = connection.execute("SELECT COUNT(*) FROM symbol_vectors").fetchone()
    total_vectors = int(count_row[0]) if count_row is not None else 0
    if total_vectors == 0:
        return ()
    oversample_target = max(
        settings.vector_min_candidates,
        checked_limit * settings.vector_oversample_factor,
    )
    shortlist_k = min(total_vectors, oversample_target)
    pass1_rows = connection.execute(
        "SELECT rowid, distance FROM symbol_vectors_vec "
        "WHERE embedding MATCH vec_bit(?) AND k = ? "
        "ORDER BY distance ASC",
        (query_pair.bit_vector, shortlist_k),
    ).fetchall()
    if not pass1_rows:
        return ()
    hamming_by_rowid = {int(row[0]): max(0, round(float(row[1]))) for row in pass1_rows}
    rescored_hits = _rescore_shortlist_int8(connection, hamming_by_rowid, query_pair.int8_vector)
    rescored_hits.sort(
        key=lambda hit: (-hit.cosine_similarity, hit.hamming_distance, hit.symbol_id)
    )
    return tuple(rescored_hits[:checked_limit])


def count_vectors(connection: sqlite3.Connection) -> int:
    """Return total quantized symbol vectors persisted in symbol_vectors."""
    row = connection.execute("SELECT COUNT(*) FROM symbol_vectors").fetchone()
    return int(row[0]) if row is not None else 0


def fetch_unembedded_symbol_ids(connection: sqlite3.Connection, limit: int) -> tuple[str, ...]:
    """Return ordered symbol_ids currently awaiting Phase-2 vector embedding."""
    checked_limit = require_strict_int(limit, "limit", minimum=1)
    rows = connection.execute(
        "SELECT symbol_id FROM symbols WHERE is_embedded = 0 "
        "ORDER BY file_path ASC, start_line ASC, symbol_id ASC LIMIT ?",
        (checked_limit,),
    ).fetchall()
    return tuple(str(row[0]) for row in rows)


def filter_unembedded_symbol_ids(
    connection: sqlite3.Connection,
    symbol_ids: Sequence[str],
) -> frozenset[str]:
    """Return subset of candidate symbol_ids whose is_embedded flag is currently 0."""
    unique_ids = list(dict.fromkeys(sym_id for sym_id in symbol_ids if sym_id))
    if not unique_ids:
        return frozenset()
    unembedded: set[str] = set()
    for id_batch in _chunked_values(unique_ids):
        placeholders = ", ".join("?" for _ in id_batch)
        rows = connection.execute(
            f"SELECT symbol_id FROM symbols "
            f"WHERE is_embedded = 0 AND symbol_id IN ({placeholders})",
            id_batch,
        ).fetchall()
        unembedded.update(str(row[0]) for row in rows)
    return frozenset(unembedded)
