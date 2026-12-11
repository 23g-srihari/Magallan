"""Exhaustive tests for Step 4.2 pure diff planning and atomic SQLite file upserts."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from magallan.adapters.parsing.tree_sitter_parser import TreeSitterCodeParser
from magallan.adapters.storage import SqliteIndexStore, sqlite_files
from magallan.domain.contracts import (
    FileSkeleton,
    ParsedFile,
    SymbolChunk,
    SymbolKind,
    build_symbol_id,
    build_symbol_key,
)
from magallan.domain.indexing import StoredSymbolSnapshot, plan_file_sync
from magallan.domain.tokenization import compute_file_hash, compute_symbol_hash
from magallan.errors import StorageError

TIME_T1 = datetime(2026, 12, 6, 11, 0, 0, tzinfo=UTC)
TIME_T2 = TIME_T1 + timedelta(minutes=5)


def _make_symbol(file_path: str, name: str, start_line: int, body: str) -> SymbolChunk:
    sig = f"def {name}() -> int:"
    return SymbolChunk(
        symbol_id=build_symbol_id(file_path, name),
        symbol_key=build_symbol_key(file_path, name, SymbolKind.FUNCTION, sig),
        file_path=file_path,
        language="python",
        kind=SymbolKind.FUNCTION,
        name=name,
        qualified_name=name,
        signature=sig,
        body=body,
        start_line=start_line,
        end_line=start_line + 1,
        content_hash=compute_symbol_hash(name, sig, body),
        token_count=8,
    )


def _make_parsed(file_path: str, raw_bytes: bytes, symbols: tuple[SymbolChunk, ...]) -> ParsedFile:
    return ParsedFile(
        file_skeleton=FileSkeleton(
            file_path=file_path,
            language="python",
            file_hash=compute_file_hash(raw_bytes),
            skeleton_text="def stub(): ...",
            token_count=4,
            line_count=10,
            indexed_at=TIME_T1,
        ),
        symbols=symbols,
    )


def test_plan_file_sync_skips_unchanged_file_and_tracks_pending_embeddings() -> None:
    """Skip unchanged file_hash cleanly -> zero writes and preserves unembedded queue ids."""
    payload = b"def a(): return 1\n"
    sym_a = _make_symbol("src/mod.py", "a", 1, "def a(): return 1")
    parsed = _make_parsed("src/mod.py", payload, (sym_a,))
    snap_a = StoredSymbolSnapshot(
        symbol_id=sym_a.symbol_id,
        symbol_key=sym_a.symbol_key,
        start_line=1,
        end_line=2,
        content_hash=sym_a.content_hash,
        is_embedded=False,
    )
    sync_plan = plan_file_sync(parsed.file_skeleton.file_hash, (snap_a,), parsed)
    assert sync_plan.file_unchanged is True
    assert sync_plan.unchanged_symbol_ids == (sym_a.symbol_id,)
    assert not sync_plan.shifted_symbols
    assert not sync_plan.upserted_symbols
    assert not sync_plan.deleted_symbol_ids
    assert sync_plan.embedding_queue_ids == (sym_a.symbol_id,)


def test_plan_file_sync_classifies_unchanged_shifted_modified_new_and_deleted() -> None:
    """Classify mixed symbol edits in one file -> queues only modified and new symbols."""
    sym_alpha = _make_symbol("src/m.py", "alpha", 1, "def alpha(): return 1")
    sym_beta_new = _make_symbol("src/m.py", "beta", 15, "def beta(): return 2")
    sym_gamma_edit = _make_symbol("src/m.py", "gamma", 25, "def gamma(): return 999")
    sym_delta = _make_symbol("src/m.py", "delta", 35, "def delta(): return 4")
    parsed = _make_parsed(
        "src/m.py", b"updated", (sym_alpha, sym_beta_new, sym_gamma_edit, sym_delta)
    )
    stored = (
        StoredSymbolSnapshot(
            symbol_id=sym_alpha.symbol_id,
            symbol_key=sym_alpha.symbol_key,
            start_line=1,
            end_line=2,
            content_hash=sym_alpha.content_hash,
            is_embedded=True,
        ),
        StoredSymbolSnapshot(
            symbol_id=sym_beta_new.symbol_id,
            symbol_key=sym_beta_new.symbol_key,
            start_line=5,
            end_line=6,
            content_hash=sym_beta_new.content_hash,
            is_embedded=True,
        ),
        StoredSymbolSnapshot(
            symbol_id=sym_gamma_edit.symbol_id,
            symbol_key=sym_gamma_edit.symbol_key,
            start_line=25,
            end_line=26,
            content_hash="f" * 64,
            is_embedded=True,
        ),
        StoredSymbolSnapshot(
            symbol_id="src/m.py::old_fn",
            symbol_key="src/m.py::old_fn[function:000000000000]",
            start_line=40,
            end_line=42,
            content_hash="e" * 64,
            is_embedded=True,
        ),
    )
    sync_plan = plan_file_sync("0" * 64, stored, parsed)
    assert sync_plan.file_unchanged is False
    assert sync_plan.unchanged_symbol_ids == (sym_alpha.symbol_id,)
    assert [p.symbol_id for p in sync_plan.shifted_symbols] == [sym_beta_new.symbol_id]
    assert sync_plan.shifted_symbols[0].start_line == 15
    assert [c.symbol_id for c in sync_plan.upserted_symbols] == [
        sym_gamma_edit.symbol_id,
        sym_delta.symbol_id,
    ]
    assert sync_plan.deleted_symbol_ids == ("src/m.py::old_fn",)
    assert sync_plan.embedding_queue_ids == (sym_gamma_edit.symbol_id, sym_delta.symbol_id)


def test_real_parser_round_trip_preserves_skeleton_symbols_and_edges(tmp_path: Path) -> None:
    """Parse real Python module, upsert to SQLite, and read back -> 100% contract fidelity."""
    source = (
        b"from app.db import Session\n\n"
        b"MAX_RETRIES = 3\n\n"
        b"class Repo(BaseRepo):\n"
        b"    def save(self, row: dict) -> None:\n"
        b"        self.commit()\n"
        b"        validate(row)\n"
    )
    parsed = TreeSitterCodeParser().parse_file("src/repo.py", source, TIME_T1)
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        sync_res = store.upsert_parsed_file(parsed)
        assert sync_res.was_unchanged is False
        assert sync_res.upserted_count == len(parsed.symbols)
        assert len(sync_res.embedding_queue_ids) == len(parsed.symbols)
        store.close()

        assert store.list_indexed_files() == frozenset({"src/repo.py"})
        assert store.get_file_skeleton("src\\repo.py") == parsed.file_skeleton
        assert store.get_file_symbols("src/repo.py") == parsed.symbols
        assert store.get_file_edges("src/repo.py") == parsed.edges
        snap_health = store.health()
        assert snap_health.total_files == 1
        assert snap_health.total_symbols == len(parsed.symbols)
        assert snap_health.embedded_symbols == 0
        assert snap_health.last_synced_at == TIME_T1


def test_line_shift_preserves_embeddings_and_updates_lines_and_edges(tmp_path: Path) -> None:
    """Shift lines at top of file after embedding -> preserves is_embedded=1 and shifts spans."""
    parser = TreeSitterCodeParser()
    base_code = b"def one():\n    return call_a()\n\ndef two():\n    return call_b()\n"
    parsed_v1 = parser.parse_file("src/mod.py", base_code, TIME_T1)

    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        store.upsert_parsed_file(parsed_v1)
        assert store._connection is not None
        with store._connection:
            store._connection.execute("UPDATE symbols SET is_embedded = 1")
        assert store.upsert_parsed_file(parsed_v1).was_unchanged is True

        shifted_code = (b"\n" * 8) + base_code
        parsed_v2 = parser.parse_file("src/mod.py", shifted_code, TIME_T2)
        shift_res = store.upsert_parsed_file(parsed_v2)
        assert shift_res.was_unchanged is False
        assert shift_res.shifted_count == 2
        assert shift_res.upserted_count == 0
        assert shift_res.deleted_count == 0
        assert shift_res.embedding_queue_ids == ()

        snap_health = store.health()
        assert snap_health.embedded_symbols == 2
        assert snap_health.last_synced_at == TIME_T2
        assert [s.start_line for s in store.get_file_symbols("src/mod.py")] == [9, 12]
        assert [e.line_number for e in store.get_file_edges("src/mod.py")] == [10, 13]
        assert store._connection.execute(
            "SELECT phase_status FROM files WHERE file_path = 'src/mod.py'"
        ).fetchone() == (2,)


def test_editing_one_function_resets_only_its_embedding_flag(tmp_path: Path) -> None:
    """Edit middle function body and shift third -> only edited symbol resets is_embedded=0."""
    parser = TreeSitterCodeParser()
    code_v1 = (
        b"def fn_a():\n    return 1\n\ndef fn_b():\n    return 2\n\ndef fn_c():\n    return 3\n"
    )
    code_v2 = (
        b"def fn_a():\n    return 1\n\n"
        b"def fn_b():\n    step = 2\n    return step + 10\n\n"
        b"def fn_c():\n    return 3\n"
    )
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        store.upsert_parsed_file(parser.parse_file("src/calc.py", code_v1, TIME_T1))
        assert store._connection is not None
        with store._connection:
            store._connection.execute("UPDATE symbols SET is_embedded = 1")

        diff_res = store.upsert_parsed_file(parser.parse_file("src/calc.py", code_v2, TIME_T2))
        assert diff_res.unchanged_count == 1
        assert diff_res.shifted_count == 1
        assert diff_res.upserted_count == 1
        assert diff_res.embedding_queue_ids == ("src/calc.py::fn_b",)

        rows = store._connection.execute(
            "SELECT name, is_embedded FROM symbols ORDER BY start_line"
        ).fetchall()
        assert rows == [("fn_a", 1), ("fn_b", 0), ("fn_c", 1)]


def test_giant_function_subblock_shift_preserves_parts_until_modified(tmp_path: Path) -> None:
    """Shift a >400-token giant function -> sub-block parts keep is_embedded=1 and update lines."""
    parser = TreeSitterCodeParser()
    lines = ["def giant_worker(x: int) -> int:", "    total = 0"]
    for idx in range(70):
        lines.extend([f"    if x > {idx}:", f"        total += {idx + 1}"])
    lines.append("    return total")
    giant_bytes = ("\n".join(lines) + "\n").encode("utf-8")
    parsed_v1 = parser.parse_file("src/giant.py", giant_bytes, TIME_T1)
    assert len(parsed_v1.symbols) > 1

    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        store.upsert_parsed_file(parsed_v1)
        assert store._connection is not None
        with store._connection:
            store._connection.execute("UPDATE symbols SET is_embedded = 1")

        parsed_v2 = parser.parse_file("src/giant.py", b"\n\n\n" + giant_bytes, TIME_T2)
        shift_res = store.upsert_parsed_file(parsed_v2)
        assert shift_res.shifted_count == len(parsed_v1.symbols)
        assert shift_res.upserted_count == 0
        assert shift_res.embedding_queue_ids == ()
        assert store.get_file_symbols("src/giant.py")[0].start_line == 4


def test_delete_file_and_windows_case_rename_clean_old_state(tmp_path: Path) -> None:
    """Handle Windows case-only rename and delete_file -> zero orphan rows remain."""
    parser = TreeSitterCodeParser()
    payload = b"def run():\n    return helper()\n"
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        store.upsert_parsed_file(parser.parse_file("src/App.py", payload, TIME_T1))
        store.upsert_parsed_file(parser.parse_file("src/app.py", payload, TIME_T2))
        assert store.list_indexed_files() == frozenset({"src/app.py"})
        assert store.get_file_symbols("src/App.py") == ()
        assert len(store.get_file_symbols("src/app.py")) == 1

        assert store.delete_file("src\\app.py") is True
        assert store.delete_file("src/app.py") is False
        assert store.list_indexed_files() == frozenset()
        assert store.get_file_skeleton("src/app.py") is None
        assert store.get_file_edges("src/app.py") == ()


def test_upsert_rolls_back_atomically_when_mid_transaction_error_occurs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Abort transaction midway via simulated SQLite failure -> previous file state stays intact."""
    parser = TreeSitterCodeParser()
    parsed_v1 = parser.parse_file("src/tx.py", b"def v1(): return call_v1()\n", TIME_T1)
    parsed_v2 = parser.parse_file("src/tx.py", b"def v2(): return call_v2()\n", TIME_T2)
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        store.upsert_parsed_file(parsed_v1)

        def _boom(*_args: object) -> None:
            raise sqlite3.OperationalError("simulated disk glitch")

        monkeypatch.setattr(sqlite_files, "_replace_file_edges", _boom)
        with pytest.raises(StorageError) as exc_info:
            store.upsert_parsed_file(parsed_v2)
        assert exc_info.value.retryable is True
        assert store.get_file_skeleton("src/tx.py") == parsed_v1.file_skeleton
        assert store.get_file_symbols("src/tx.py") == parsed_v1.symbols
        assert store.get_file_edges("src/tx.py") == parsed_v1.edges


def test_missing_db_reads_unsafe_paths_and_external_delete_recovery(tmp_path: Path) -> None:
    """Return empty results when DB absent, block path escapes, and heal external delete -> ok."""
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        assert store.list_indexed_files() == frozenset()
        assert store.get_file_skeleton("src/a.py") is None
        assert store.get_file_symbols("src/a.py") == ()
        assert store.get_file_edges("src/a.py") == ()
        assert not (tmp_path / ".magallan").exists()

        for bad_path in ("../secret.py", "/abs/path.py"):
            with pytest.raises(StorageError) as exc_info:
                store.delete_file(bad_path)
            assert exc_info.value.code == "invalid_repo_path"

        parsed = TreeSitterCodeParser().parse_file("src/live.py", b"def ok(): pass\n", TIME_T1)
        store.upsert_parsed_file(parsed)
        store.close()
        store.db_path.unlink()
        recreated = store.upsert_parsed_file(parsed)
        assert recreated.upserted_count == 1
        assert store.health().is_healthy is True
