"""Safe SQLite WAL truncation, FTS5 optimization, and SSD-guarded VACUUM compaction."""

import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from magallan.adapters.storage.schema import apply_connection_pragmas, load_sqlite_vec
from magallan.adapters.storage.sqlite_health import (
    resolve_settings_db_path,
    validate_workspace_root,
)
from magallan.config import MagallanSettings, load_settings
from magallan.domain.indexing import check_ssd_free_space
from magallan.errors import StorageError

COMPACT_SSD_BUFFER_BYTES = 50_000_000
AUTO_COMPACT_MIN_FREELIST_BYTES = 1_048_576
AUTO_COMPACT_MIN_WASTE_RATIO = 0.20
AUTO_COMPACT_MAX_WAL_BYTES = 4_194_304


def _measure_sqlite_footprint(db_path: Path) -> int:
    return sum(p.stat().st_size for s in ("", "-wal") if (p := Path(f"{db_path}{s}")).is_file())


def should_auto_compact_db(db_path: Path, settings: MagallanSettings) -> bool:
    """Return True when wasted SQLite freelist pages or WAL size justify auto-compaction."""
    if not db_path.is_file():
        return False
    wal_path = Path(f"{db_path}-wal")
    if wal_path.is_file() and wal_path.stat().st_size >= AUTO_COMPACT_MAX_WAL_BYTES:
        return True
    try:
        with closing(
            sqlite3.connect(
                f"{db_path.as_uri()}?mode=ro",
                uri=True,
                timeout=settings.busy_timeout_ms / 1000.0,
            )
        ) as conn:
            apply_connection_pragmas(conn, settings, read_only=True)
            pages_row = conn.execute("PRAGMA page_count").fetchone()
            free_row = conn.execute("PRAGMA freelist_count").fetchone()
            size_row = conn.execute("PRAGMA page_size").fetchone()
    except sqlite3.Error:
        return False
    page_count = int(pages_row[0]) if pages_row else 0
    free_count = int(free_row[0]) if free_row else 0
    page_size = int(size_row[0]) if size_row else 4096
    wasted_bytes = free_count * page_size
    if wasted_bytes < AUTO_COMPACT_MIN_FREELIST_BYTES or page_count <= 0:
        return False
    return (free_count / page_count) >= AUTO_COMPACT_MIN_WASTE_RATIO


def _optimize_fts_and_stats(conn: sqlite3.Connection) -> None:
    for table_name in ("skeleton_fts", "symbols_fts"):
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        if has_table is not None:
            conn.execute(f"INSERT INTO {table_name}({table_name}) VALUES('optimize')")
    conn.execute("PRAGMA optimize")


def compact_sqlite_db(
    workspace_root: Path,
    *,
    settings: MagallanSettings | None = None,
    free_bytes_fn: Callable[[], int] | None = None,
) -> tuple[int, int]:
    """Flush WAL, optimize FTS5 tables, and VACUUM index.db; return (before, after) bytes."""
    effective = settings or load_settings()
    root = validate_workspace_root(workspace_root)
    db_path = resolve_settings_db_path(root, effective)
    if not db_path.is_file():
        raise StorageError(f"Cannot compact missing index database: {db_path}")
    before_bytes = _measure_sqlite_footprint(db_path)
    free_bytes = (
        free_bytes_fn() if free_bytes_fn is not None else shutil.disk_usage(db_path.parent).free
    )
    ssd = check_ssd_free_space(free_bytes, before_bytes, buffer_bytes=COMPACT_SSD_BUFFER_BYTES)
    if not ssd.allowed:
        raise StorageError(ssd.reason, code="insufficient_disk_space", retryable=True)
    try:
        with closing(
            sqlite3.connect(str(db_path), timeout=effective.busy_timeout_ms / 1000.0)
        ) as conn:
            apply_connection_pragmas(conn, effective, read_only=False)
            load_sqlite_vec(conn)
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            free_row = conn.execute("PRAGMA freelist_count").fetchone()
            free_count = int(free_row[0]) if free_row else 0
            if free_count > 0:
                _optimize_fts_and_stats(conn)
                conn.commit()
                conn.execute("VACUUM")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error as exc:
        msg = str(exc).lower()
        if "locked" in msg or "busy" in msg:
            raise StorageError(
                "Database is in use by another process. Close any open IDE/server and retry.",
                code="db_locked",
                retryable=True,
            ) from exc
        raise StorageError(f"Failed to compact SQLite database: {exc}") from exc
    return before_bytes, _measure_sqlite_footprint(db_path)
