"""Exhaustive tests for Step 4.1 SQLite bootstrap, PRAGMAs, health, and self-healing."""

import logging
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from codepack.adapters.storage import SCHEMA_VERSION, SqliteIndexStore
from codepack.adapters.storage.schema import (
    META_LAST_SYNCED_AT_KEY,
    META_SCHEMA_VERSION_KEY,
    REQUIRED_TABLES,
)
from codepack.config import CodePackSettings, ConfigurationError, load_settings
from codepack.domain.contracts import IndexStatusReason
from codepack.errors import StorageError
from codepack.ports import IndexStore

FIXED_UTC_NOW = datetime(2026, 12, 6, 10, 0, 0, tzinfo=UTC)
DIGEST_A = "a" * 64


def _fixed_clock() -> datetime:
    return FIXED_UTC_NOW


def _seed_sample_index(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            conn.execute(
                "INSERT INTO files (file_path, canonical_path, language, file_hash, "
                "skeleton_text, token_count, line_count, indexed_at, diagnostics_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "src/app.py",
                    "src/app.py",
                    "python",
                    DIGEST_A,
                    "def run(): ...",
                    4,
                    2,
                    FIXED_UTC_NOW.isoformat(),
                    "{}",
                ),
            )
            for idx, embedded_flag in ((1, 1), (2, 0)):
                conn.execute(
                    "INSERT INTO symbols (symbol_id, symbol_key, file_path, language, kind, "
                    "name, qualified_name, signature, docstring, body, start_line, end_line, "
                    "content_hash, token_count, is_embedded) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        f"src/app.py::fn_{idx}",
                        f"src/app.py::fn_{idx}[function:abc{idx}]",
                        "src/app.py",
                        "python",
                        "function",
                        f"fn_{idx}",
                        f"fn_{idx}",
                        f"def fn_{idx}():",
                        "",
                        f"def fn_{idx}(): return {idx}",
                        idx,
                        idx + 1,
                        DIGEST_A,
                        5,
                        embedded_flag,
                    ),
                )
            conn.execute(
                "INSERT INTO edges (source_file, source_symbol, target_name, target_file, "
                "kind, line_number, resolution_status, confidence) "
                "VALUES ('src/app.py', 'fn_1', 'helper', NULL, 'calls', 2, 'external', 1.0)"
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (META_LAST_SYNCED_AT_KEY, FIXED_UTC_NOW.isoformat()),
            )
    finally:
        conn.close()


def test_store_protocol_and_readonly_health_on_missing_db(tmp_path: Path) -> None:
    """Verify IndexStore protocol compliance and missing DB health -> creates zero disk files."""
    with SqliteIndexStore(tmp_path, clock=_fixed_clock) as store:
        assert isinstance(store, IndexStore)
        state = store.health()
        assert state.db_exists is False
        assert state.is_healthy is False
        assert state.status_reason == IndexStatusReason.MISSING
        assert not (tmp_path / ".codepack").exists()


def test_bootstrap_creates_schema_indexes_and_wal_pragmas(tmp_path: Path) -> None:
    """Bootstrap fresh DB and check WAL mode, RAM caps, tables, and indexes -> all active."""
    settings = load_settings({"sqlite_cache_kib": 8192, "sqlite_mmap_bytes": 16_777_216})
    with SqliteIndexStore(tmp_path, settings=settings, clock=_fixed_clock) as store:
        boot = store.bootstrap()
        assert boot.db_exists is True
        assert boot.is_healthy is True
        assert boot.status_reason == IndexStatusReason.CREATED_FRESH
        assert store.health().status_reason == IndexStatusReason.HEALTHY
        assert store._connection is not None
        assert store._connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert store._connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert store._connection.execute("PRAGMA cache_size").fetchone()[0] == -8192
        assert store._connection.execute("PRAGMA mmap_size").fetchone()[0] <= 16_777_216
        assert store._connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        table_names = {
            row[0]
            for row in store._connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert REQUIRED_TABLES.issubset(table_names)
        assert store._connection.execute(
            "SELECT value FROM meta WHERE key = ?", (META_SCHEMA_VERSION_KEY,)
        ).fetchone() == (str(SCHEMA_VERSION),)
    assert store.health().status_reason == IndexStatusReason.HEALTHY


def test_rebootstrap_is_idempotent_and_cascade_delete_cleans_children(tmp_path: Path) -> None:
    """Re-bootstrap healthy DB with rows and verify FK cascade delete -> preserved then wiped."""
    with SqliteIndexStore(tmp_path, clock=_fixed_clock) as store:
        store.bootstrap()
        store.close()
        _seed_sample_index(store.db_path)

        recheck = store.bootstrap()
        assert recheck.status_reason == IndexStatusReason.HEALTHY
        assert (recheck.total_files, recheck.total_symbols, recheck.embedded_symbols) == (1, 2, 1)
        assert recheck.last_synced_at == FIXED_UTC_NOW

        assert store._connection is not None
        with store._connection:
            store._connection.execute("DELETE FROM files WHERE file_path = 'src/app.py'")
        assert store._connection.execute("SELECT COUNT(*) FROM symbols").fetchone()[0] == 0
        assert store._connection.execute("SELECT COUNT(*) FROM edges").fetchone()[0] == 0


def test_health_reads_committed_snapshot_during_active_wal_write(tmp_path: Path) -> None:
    """Read health() concurrently while another writer holds an open WAL transaction -> healthy."""
    with SqliteIndexStore(tmp_path, clock=_fixed_clock) as store:
        store.bootstrap()
        store.close()
        _seed_sample_index(store.db_path)

        writer = sqlite3.connect(store.db_path)
        try:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute(
                "INSERT INTO files (file_path, canonical_path, language, file_hash, "
                "skeleton_text, token_count, line_count, indexed_at, diagnostics_json) "
                "VALUES ('src/new.py', 'src/new.py', 'python', ?, 'pass', 1, 1, ?, '{}')",
                (DIGEST_A, FIXED_UTC_NOW.isoformat()),
            )
            snapshot = store.health()
            assert snapshot.is_healthy is True
            assert snapshot.total_files == 1
            writer.rollback()
        finally:
            writer.close()


@pytest.mark.parametrize(
    "corruption_mode",
    ["garbage_bytes", "zero_bytes", "corrupt_mid_pages", "missing_edges", "bad_last_synced_at"],
)
def test_bootstrap_recovers_corrupt_databases_cleanly(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, corruption_mode: str
) -> None:
    """Detect corrupt DBs read-only and self-heal on bootstrap -> RECOVERED_CORRUPT_DB."""
    with SqliteIndexStore(tmp_path, clock=_fixed_clock) as store:
        store.bootstrap()
        store.close()
        if corruption_mode == "garbage_bytes":
            store.db_path.write_bytes(b"not-a-sqlite-header-at-all")
        elif corruption_mode == "zero_bytes":
            store.db_path.write_bytes(b"")
        elif corruption_mode == "corrupt_mid_pages":
            raw_bytes = bytearray(store.db_path.read_bytes())
            raw_bytes[4096:8192] = b"\xff" * 4096
            store.db_path.write_bytes(bytes(raw_bytes))
        elif corruption_mode == "missing_edges":
            conn = sqlite3.connect(store.db_path)
            with conn:
                conn.execute("DROP TABLE edges")
            conn.close()
        else:
            conn = sqlite3.connect(store.db_path)
            with conn:
                conn.execute(
                    "INSERT INTO meta (key, value) VALUES (?, ?)",
                    (META_LAST_SYNCED_AT_KEY, "invalid-date"),
                )
            conn.close()
        Path(f"{store.db_path}-wal").write_bytes(b"stale-wal-garbage")

        ro_health = store.health()
        assert (ro_health.db_exists, ro_health.is_healthy) == (True, False)
        assert ro_health.status_reason == IndexStatusReason.CORRUPT_DB

        caplog.set_level(logging.WARNING)
        healed = store.bootstrap()
        assert healed.is_healthy is True
        assert healed.status_reason == IndexStatusReason.RECOVERED_CORRUPT_DB
        assert any("Rebuilding CodePack index database" in rec.message for rec in caplog.records)


@pytest.mark.parametrize("bad_version", ["0", "999", "not_an_int"])
def test_bootstrap_rebuilds_on_schema_version_mismatch(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, bad_version: str
) -> None:
    """Detect incompatible schema_version and wipe/rebuild fresh -> REBUILT_SCHEMA_MISMATCH."""
    with SqliteIndexStore(tmp_path, clock=_fixed_clock) as store:
        store.bootstrap()
        store.close()
        _seed_sample_index(store.db_path)
        conn = sqlite3.connect(store.db_path)
        with conn:
            conn.execute(
                "UPDATE meta SET value = ? WHERE key = ?",
                (bad_version, META_SCHEMA_VERSION_KEY),
            )
        conn.close()

        ro_health = store.health()
        assert (ro_health.db_exists, ro_health.is_healthy) == (True, False)
        assert ro_health.status_reason == IndexStatusReason.SCHEMA_MISMATCH

        caplog.set_level(logging.WARNING)
        rebuilt = store.bootstrap()
        assert rebuilt.is_healthy is True
        assert rebuilt.total_files == 0
        assert rebuilt.status_reason == IndexStatusReason.REBUILT_SCHEMA_MISMATCH
        assert "Rebuilding CodePack index database" in caplog.text


def test_bootstrap_cleans_orphaned_wal_when_db_deleted(tmp_path: Path) -> None:
    """Delete index.db while leaving orphan -wal/-shm -> rebuilds cleanly as CREATED_FRESH."""
    with SqliteIndexStore(tmp_path, clock=_fixed_clock) as store:
        store.bootstrap()
        store.close()
        store.db_path.unlink()
        Path(f"{store.db_path}-wal").write_bytes(b"corrupt-orphan-wal")
        Path(f"{store.db_path}-shm").write_bytes(b"corrupt-orphan-shm")

        assert store.health().status_reason == IndexStatusReason.MISSING
        created = store.bootstrap()
        assert created.is_healthy is True
        assert created.status_reason == IndexStatusReason.CREATED_FRESH


def test_store_rejects_naive_clock_missing_root_and_directory_collisions(tmp_path: Path) -> None:
    """Reject missing root, naive clock, DB dir collision, and bad RAM caps -> raised errors."""
    with pytest.raises(StorageError, match="does not exist"):
        SqliteIndexStore(tmp_path / "missing_workspace")
    (tmp_path / ".codepack" / "index.db").mkdir(parents=True)
    with pytest.raises(StorageError, match="directory"):
        SqliteIndexStore(tmp_path)
    clean_root = tmp_path / "clean_repo"
    clean_root.mkdir()
    naive_time = datetime.fromisoformat("2026-12-06T10:00:00")
    with pytest.raises(ValueError, match="timezone-aware"):
        SqliteIndexStore(clean_root, clock=lambda: naive_time).bootstrap()
    for bad_override in (
        {"sqlite_cache_kib": 100},
        {"sqlite_cache_kib": True},
        {"sqlite_mmap_bytes": -1},
        {"sqlite_mmap_bytes": 1_000_000_000},
    ):
        with pytest.raises(ConfigurationError):
            load_settings(bad_override)
    assert CodePackSettings().sqlite_cache_kib == 16_384
    assert load_settings({"sqlite_mmap_bytes": 0}).sqlite_mmap_bytes == 0


def test_bootstrap_raises_retryable_error_when_corrupt_db_cannot_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulate Windows lock blocking corrupt DB removal -> StorageError with retryable=True."""
    with SqliteIndexStore(tmp_path, clock=_fixed_clock) as store:
        (tmp_path / ".codepack").mkdir(parents=True)
        store.db_path.write_bytes(b"broken")

        def _blocked_unlink(self_path: Path, missing_ok: bool = False) -> None:
            del missing_ok
            if self_path == store.db_path:
                raise PermissionError("Locked by another process")

        monkeypatch.setattr(Path, "unlink", _blocked_unlink)
        with pytest.raises(StorageError) as exc_info:
            store.bootstrap()
        assert exc_info.value.retryable is True
        assert exc_info.value.code == "db_locked_or_unwritable"


def test_store_supports_unicode_spaces_and_blocks_workspace_escapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Handle spaces/Unicode paths and reject symlink or resolved workspace escapes -> accurate."""
    unicode_root = tmp_path / "Code Pack 🚀 Dev"
    unicode_root.mkdir()
    with SqliteIndexStore(unicode_root, clock=_fixed_clock) as store:
        assert store.bootstrap().is_healthy is True
        assert store.health().is_healthy is True

    outside_db = tmp_path / "outside.db"
    outside_db.write_bytes(b"")
    escape_root = tmp_path / "escape_repo"
    (escape_root / ".codepack").mkdir(parents=True)
    try:
        os.symlink(outside_db, escape_root / ".codepack" / "index.db")
    except (OSError, NotImplementedError):
        original_resolve = Path.resolve

        def _fake_escape_resolve(self_path: Path, strict: bool = False) -> Path:
            if self_path.name == "index.db":
                return outside_db
            return original_resolve(self_path, strict=strict)

        monkeypatch.setattr(Path, "resolve", _fake_escape_resolve)
    with pytest.raises(StorageError, match="escapes workspace"):
        SqliteIndexStore(escape_root)
