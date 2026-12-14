"""Batched SQLite write transactions, bulk hash reads, and fresh schema creation."""

import sqlite3
from collections.abc import Sequence
from datetime import datetime

from magallan.adapters.storage.schema import (
    META_CREATED_AT_KEY,
    META_EMBEDDING_DIM_KEY,
    META_EMBEDDING_MODEL_KEY,
    META_SCHEMA_VERSION_KEY,
    SCHEMA_FTS_STATEMENTS,
    SCHEMA_INDEX_STATEMENTS,
    SCHEMA_TABLE_STATEMENTS,
    SCHEMA_VERSION,
    build_vector_table_statement,
)
from magallan.adapters.storage.sqlite_files import apply_parsed_file_ops
from magallan.config import MagallanSettings
from magallan.domain.contracts import FileSyncResult, ParsedFile


def upsert_parsed_files_batch_tx(
    connection: sqlite3.Connection,
    parsed_files: Sequence[ParsedFile],
) -> tuple[FileSyncResult, ...]:
    """Commit a batch of ParsedFiles inside one single atomic SQLite transaction."""
    if not parsed_files:
        return ()
    with connection:
        return tuple(apply_parsed_file_ops(connection, parsed_file) for parsed_file in parsed_files)


def fetch_file_hashes_map(connection: sqlite3.Connection) -> dict[str, str]:
    """Load all stored file_path -> file_hash pairs in one single SQL query."""
    rows = connection.execute("SELECT file_path, file_hash FROM files").fetchall()
    return {str(row[0]): str(row[1]) for row in rows}


def initialize_fresh_schema_tx(
    connection: sqlite3.Connection,
    settings: MagallanSettings,
    created_at: datetime,
) -> None:
    """Create all core tables, FTS5 tables, vector tables, indexes, and metadata atomically."""
    with connection:
        for table_sql in SCHEMA_TABLE_STATEMENTS:
            connection.execute(table_sql)
        for fts_sql in SCHEMA_FTS_STATEMENTS:
            connection.execute(fts_sql)
        connection.execute(build_vector_table_statement(settings.embedding_dim))
        for index_sql in SCHEMA_INDEX_STATEMENTS:
            connection.execute(index_sql)
        connection.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [
                (META_SCHEMA_VERSION_KEY, str(SCHEMA_VERSION)),
                (META_EMBEDDING_DIM_KEY, str(settings.embedding_dim)),
                (META_EMBEDDING_MODEL_KEY, settings.embedding_model),
                (META_CREATED_AT_KEY, created_at.isoformat()),
            ],
        )
