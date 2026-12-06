"""SQLite schema constants, DDL statements, and PRAGMA tuning builders."""

import sqlite3

from codepack.config import CodePackSettings

SCHEMA_VERSION = 2
META_SCHEMA_VERSION_KEY = "schema_version"
META_CREATED_AT_KEY = "created_at"
META_LAST_SYNCED_AT_KEY = "last_synced_at"
REQUIRED_TABLES = frozenset({"meta", "files", "symbols", "edges", "symbols_fts", "skeletons_fts"})

SCHEMA_TABLE_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS files (
        file_path TEXT PRIMARY KEY,
        canonical_path TEXT NOT NULL,
        language TEXT NOT NULL,
        file_hash TEXT NOT NULL,
        skeleton_text TEXT NOT NULL,
        token_count INTEGER NOT NULL CHECK (token_count >= 0),
        line_count INTEGER NOT NULL CHECK (line_count >= 0),
        indexed_at TEXT NOT NULL,
        parse_errors INTEGER NOT NULL DEFAULT 0 CHECK (parse_errors >= 0),
        is_partial INTEGER NOT NULL DEFAULT 0 CHECK (is_partial IN (0, 1)),
        diagnostics_json TEXT NOT NULL,
        phase_status INTEGER NOT NULL DEFAULT 1 CHECK (phase_status IN (1, 2))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS symbols (
        symbol_id TEXT PRIMARY KEY,
        symbol_key TEXT NOT NULL,
        file_path TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
        language TEXT NOT NULL,
        kind TEXT NOT NULL,
        name TEXT NOT NULL,
        qualified_name TEXT NOT NULL,
        signature TEXT NOT NULL,
        docstring TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL,
        start_line INTEGER NOT NULL CHECK (start_line >= 1),
        end_line INTEGER NOT NULL CHECK (end_line >= start_line),
        content_hash TEXT NOT NULL,
        token_count INTEGER NOT NULL CHECK (token_count >= 0),
        parent_symbol_id TEXT,
        part_index INTEGER,
        part_count INTEGER,
        is_partial INTEGER NOT NULL DEFAULT 0 CHECK (is_partial IN (0, 1)),
        is_embedded INTEGER NOT NULL DEFAULT 0 CHECK (is_embedded IN (0, 1))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS edges (
        edge_id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_file TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
        source_symbol TEXT NOT NULL,
        target_name TEXT NOT NULL,
        target_file TEXT,
        kind TEXT NOT NULL,
        line_number INTEGER NOT NULL CHECK (line_number >= 1),
        resolution_status TEXT NOT NULL,
        confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0)
    )
    """,
)

SCHEMA_FTS_STATEMENTS: tuple[str, ...] = (
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts USING fts5(
        qualified_name,
        file_path,
        signature,
        raw_text,
        split_tokens,
        tokenize="unicode61 tokenchars '_'",
        content='',
        contentless_delete=1
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS skeletons_fts USING fts5(
        file_path,
        skeleton_text,
        split_tokens,
        tokenize="unicode61 tokenchars '_'",
        content='',
        contentless_delete=1
    )
    """,
)

SCHEMA_INDEX_STATEMENTS: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_files_canonical_path ON files(canonical_path)",
    "CREATE INDEX IF NOT EXISTS idx_symbols_file_line ON symbols(file_path, start_line)",
    "CREATE INDEX IF NOT EXISTS idx_symbols_key ON symbols(symbol_key)",
    "CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name)",
    "CREATE INDEX IF NOT EXISTS idx_symbols_embedded ON symbols(is_embedded)",
    "CREATE INDEX IF NOT EXISTS idx_edges_source_file ON edges(source_file)",
    "CREATE INDEX IF NOT EXISTS idx_edges_target_file ON edges(target_file)",
    "CREATE INDEX IF NOT EXISTS idx_edges_target_name ON edges(target_name)",
)


def build_connection_pragmas(settings: CodePackSettings, *, read_only: bool) -> tuple[str, ...]:
    """Return ordered SQLite PRAGMA statements enforcing WAL, foreign keys, and RAM caps."""
    pragmas: list[str] = [
        f"PRAGMA busy_timeout = {settings.busy_timeout_ms}",
        "PRAGMA foreign_keys = ON",
        f"PRAGMA cache_size = -{settings.sqlite_cache_kib}",
        f"PRAGMA mmap_size = {settings.sqlite_mmap_bytes}",
        "PRAGMA temp_store = MEMORY",
    ]
    if read_only:
        pragmas.append("PRAGMA query_only = ON")
    else:
        pragmas.append("PRAGMA journal_mode = WAL")
        pragmas.append("PRAGMA synchronous = NORMAL")
    return tuple(pragmas)


def apply_connection_pragmas(
    connection: sqlite3.Connection,
    settings: CodePackSettings,
    *,
    read_only: bool,
) -> None:
    """Apply PRAGMA settings to an open SQLite connection."""
    for pragma_sql in build_connection_pragmas(settings, read_only=read_only):
        connection.execute(pragma_sql)
