"""Exhaustive tests for Step 4.4 two-pass bit + int8 vector index, sync, and chaos cases."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from magallan.adapters.parsing.tree_sitter_parser import TreeSitterCodeParser
from magallan.adapters.storage import SqliteIndexStore, SqliteVectorIndex
from magallan.config import load_settings
from magallan.domain.contracts import IndexStatusReason, SymbolVectorInput
from magallan.errors import StorageError

TIME_T1 = datetime(2026, 12, 6, 14, 0, 0, tzinfo=UTC)
TIME_T2 = TIME_T1 + timedelta(minutes=5)


def _basis_vector(dim: int, weights: dict[int, float]) -> tuple[float, ...]:
    vector_components = [0.0] * dim
    for axis, magnitude in weights.items():
        vector_components[axis] = magnitude
    return tuple(vector_components)


def test_two_pass_vector_search_rescores_int8_above_bit_tie(tmp_path: Path) -> None:
    """Verify Pass 2 int8 cosine overrides Pass 1 bit tie and orders deterministically."""
    settings = load_settings(
        {"embedding_dim": 16, "vector_oversample_factor": 4, "vector_min_candidates": 8}
    )
    parser = TreeSitterCodeParser()
    code_bytes = (
        b"def weak_bit_trap(): return 1\n"
        b"def exact_match(): return 2\n"
        b"def exact_tie_b(): return 3\n"
        b"def exact_tie_a(): return 4\n"
    )
    query_vec = (0.99, *([-0.02] * 14), 0.001)
    weak_trap_vec = (0.35, *([-0.65] * 14), 0.25)
    exact_match_vec = (0.99, *([-0.02] * 14), -0.001)
    tie_vec = (0.70, 0.70, *([-0.02] * 14))

    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec_index,
    ):
        store.upsert_parsed_file(parser.parse_file("src/pay.py", code_bytes, TIME_T1))
        written = vec_index.upsert_vectors(
            [
                SymbolVectorInput(symbol_id="src/pay.py::weak_bit_trap", values=weak_trap_vec),
                SymbolVectorInput(symbol_id="src/pay.py::exact_match", values=exact_match_vec),
                SymbolVectorInput(symbol_id="src/pay.py::exact_tie_b", values=tie_vec),
                SymbolVectorInput(symbol_id="src/pay.py::exact_tie_a", values=tie_vec),
            ]
        )
        assert written == 4

        hits = vec_index.search_vectors(query_vec, limit=4)
        assert [hit.symbol_id for hit in hits[:2]] == [
            "src/pay.py::exact_match",
            "src/pay.py::exact_tie_a",
        ]
        assert hits[0].hamming_distance >= 1
        assert hits[0].cosine_similarity > 0.99
        assert hits[1].symbol_id == "src/pay.py::exact_tie_a"
        assert hits[2].symbol_id == "src/pay.py::exact_tie_b"
        assert hits[-1].symbol_id == "src/pay.py::weak_bit_trap"


def test_missing_empty_db_bad_limits_and_oversample_above_count(tmp_path: Path) -> None:
    """Handle missing/unembedded DB, k > row_count, and invalid limits -> clean & safe."""
    settings = load_settings(
        {"embedding_dim": 16, "vector_oversample_factor": 8, "vector_min_candidates": 64}
    )
    query_vec = _basis_vector(16, {0: 1.0})
    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec_index,
    ):
        assert vec_index.count_embedded_vectors() == 0
        assert vec_index.list_unembedded_symbol_ids() == ()
        assert vec_index.search_vectors(query_vec, limit=20) == ()
        assert not (tmp_path / ".magallan").exists()

        parsed = TreeSitterCodeParser().parse_file(
            "src/a.py", b"def f1(): return 1\ndef f2(): return 2\n", TIME_T1
        )
        store.upsert_parsed_file(parsed)
        assert vec_index.list_unembedded_symbol_ids() == ("src/a.py::f1", "src/a.py::f2")
        assert vec_index.search_vectors(query_vec, limit=20) == ()

        vec_index.upsert_vectors([SymbolVectorInput(symbol_id="src/a.py::f1", values=query_vec)])
        hits = vec_index.search_vectors(query_vec, limit=50)
        assert len(hits) == 1
        assert hits[0].symbol_id == "src/a.py::f1"

        assert store._connection is not None
        with pytest.raises(sqlite3.OperationalError, match="not authorized"):
            store._connection.execute("SELECT load_extension('nonexistent_ext')")

        for bad_limit in (0, -3, True):
            with pytest.raises(ValueError, match="limit"):
                vec_index.search_vectors(query_vec, limit=bad_limit)
        with pytest.raises(ValueError, match="dimension"):
            vec_index.search_vectors([1.0] * 8, limit=5)


def test_vector_idempotency_batch_dedupe_and_file_phase_status(tmp_path: Path) -> None:
    """Re-upsert vectors idempotently, dedupe batch, and flip phase_status -> 2 when complete."""
    settings = load_settings({"embedding_dim": 16})
    parsed = TreeSitterCodeParser().parse_file(
        "src/mod.py", b"def alpha(): return 1\ndef beta(): return 2\n", TIME_T1
    )
    vec_a1 = _basis_vector(16, {0: 1.0})
    vec_a2 = _basis_vector(16, {1: 1.0})
    vec_b = _basis_vector(16, {2: 1.0})

    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec_index,
    ):
        store.upsert_parsed_file(parsed)
        count = vec_index.upsert_vectors(
            [
                SymbolVectorInput(symbol_id="src/mod.py::alpha", values=vec_a1),
                SymbolVectorInput(symbol_id="src/mod.py::alpha", values=vec_a2),
            ]
        )
        assert count == 1
        assert vec_index.count_embedded_vectors() == 1
        assert store.health().embedded_symbols == 1
        assert store._connection is not None
        assert (
            store._connection.execute(
                "SELECT phase_status FROM files WHERE file_path = 'src/mod.py'"
            ).fetchone()[0]
            == 1
        )

        vec_index.upsert_vectors([SymbolVectorInput(symbol_id="src/mod.py::beta", values=vec_b)])
        assert store.health().embedded_symbols == 2
        assert (
            store._connection.execute(
                "SELECT phase_status FROM files WHERE file_path = 'src/mod.py'"
            ).fetchone()[0]
            == 2
        )
        assert vec_index.list_unembedded_symbol_ids() == ()
        assert vec_index.search_vectors(vec_a2, limit=1)[0].symbol_id == "src/mod.py::alpha"


def test_line_shift_keeps_vector_while_edit_rename_and_delete_purge_vec0(tmp_path: Path) -> None:
    """Preserve shifted vectors while cleaning modified, case-renamed, and deleted vec0 rows."""
    settings = load_settings({"embedding_dim": 16})
    parser = TreeSitterCodeParser()
    code_v1 = b"def alpha():\n    return 1\n\ndef beta():\n    return 2\n"
    code_v2 = b"\n\n\ndef alpha():\n    return 99\n\ndef beta():\n    return 2\n"
    vec_alpha = _basis_vector(16, {0: 1.0})
    vec_beta = _basis_vector(16, {1: 1.0})

    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec_index,
    ):
        store.upsert_parsed_file(parser.parse_file("src/Auth.py", code_v1, TIME_T1))
        vec_index.upsert_vectors(
            [
                SymbolVectorInput(symbol_id="src/Auth.py::alpha", values=vec_alpha),
                SymbolVectorInput(symbol_id="src/Auth.py::beta", values=vec_beta),
            ]
        )

        sync_v2 = store.upsert_parsed_file(parser.parse_file("src/Auth.py", code_v2, TIME_T2))
        assert sync_v2.embedding_queue_ids == ("src/Auth.py::alpha",)
        assert vec_index.count_embedded_vectors() == 1
        assert [h.symbol_id for h in vec_index.search_vectors(vec_alpha, limit=5)] == [
            "src/Auth.py::beta"
        ]

        store.upsert_parsed_file(parser.parse_file("src/auth.py", code_v2, TIME_T2))
        assert vec_index.count_embedded_vectors() == 0
        assert store._connection is not None
        assert (
            store._connection.execute("SELECT COUNT(*) FROM symbol_vectors_vec").fetchone()[0] == 0
        )

        vec_index.upsert_vectors(
            [SymbolVectorInput(symbol_id="src/auth.py::beta", values=vec_beta)]
        )
        assert store.delete_file("src/auth.py") is True
        assert store._connection.execute("SELECT COUNT(*) FROM symbol_vectors").fetchone()[0] == 0
        assert (
            store._connection.execute("SELECT COUNT(*) FROM symbol_vectors_vec").fetchone()[0] == 0
        )


def test_stale_symbol_race_explicit_delete_and_460_symbol_chunking(tmp_path: Path) -> None:
    """Skip stale IDs, delete/filter >400 unembedded chunk batches cleanly, and check flags."""
    settings = load_settings({"embedding_dim": 16})
    many_lines = "\n".join(f"def fn_{idx}(): return {idx}" for idx in range(460)) + "\n"
    parsed = TreeSitterCodeParser().parse_file("src/many.py", many_lines.encode(), TIME_T1)
    all_ids = [f"src/many.py::fn_{idx}" for idx in range(460)]

    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec_index,
    ):
        assert vec_index.filter_unembedded_ids([]) == frozenset()
        assert vec_index.filter_unembedded_ids(["src/missing.py::none"]) == frozenset()
        store.upsert_parsed_file(parsed)
        assert len(vec_index.filter_unembedded_ids([*all_ids, *all_ids[:5], "", "ghost"])) == 460
        records = [
            SymbolVectorInput(
                symbol_id=f"src/many.py::fn_{idx}",
                values=_basis_vector(16, {idx % 16: 1.0, (idx + 1) % 16: 0.2}),
            )
            for idx in range(460)
        ] + [
            SymbolVectorInput(
                symbol_id="src/gone.py::deleted_fn", values=_basis_vector(16, {0: 1.0})
            )
        ]
        assert vec_index.upsert_vectors(records) == 460
        assert vec_index.filter_unembedded_ids(all_ids) == frozenset()
        assert vec_index.delete_vectors(["src/many.py::fn_0", "src/many.py::fn_455"]) == 2
        assert vec_index.filter_unembedded_ids(all_ids) == frozenset(
            {"src/many.py::fn_0", "src/many.py::fn_455"}
        )
        assert vec_index.count_embedded_vectors() == 458
        assert store.health().embedded_symbols == 458
        assert store._connection is not None
        assert (
            store._connection.execute(
                "SELECT phase_status FROM files WHERE file_path = 'src/many.py'"
            ).fetchone()[0]
            == 1
        )
        assert vec_index.delete_vectors(all_ids) == 458
        assert vec_index.count_embedded_vectors() == 0


def test_dim_mismatch_rollback_and_corrupt_vec0_detection(tmp_path: Path) -> None:
    """Detect embedding_dim mismatch, corrupt dangling vec0 rowid, and failed write rollback."""
    settings_16 = load_settings({"embedding_dim": 16})
    settings_32 = load_settings({"embedding_dim": 32})
    parsed = TreeSitterCodeParser().parse_file(
        "src/ok.py", b"def ok_a(): return 1\ndef ok_b(): return 2\n", TIME_T1
    )

    with (
        SqliteIndexStore(tmp_path, settings=settings_16, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings_16) as vec_index,
    ):
        store.upsert_parsed_file(parsed)
        vec_index.upsert_vectors(
            [SymbolVectorInput(symbol_id="src/ok.py::ok_a", values=_basis_vector(16, {0: 1.0}))]
        )
        vec_index.close()
        store.close()

    with SqliteIndexStore(
        tmp_path, settings=settings_32, clock=lambda: TIME_T1
    ) as mismatched_store:
        assert mismatched_store.health().status_reason == IndexStatusReason.SCHEMA_MISMATCH
        rebuilt = mismatched_store.bootstrap()
        assert rebuilt.status_reason == IndexStatusReason.REBUILT_SCHEMA_MISMATCH
        mismatched_store.close()

    with (
        SqliteIndexStore(tmp_path, settings=settings_16, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(tmp_path, settings=settings_16) as vec_index,
    ):
        store.bootstrap()
        store.upsert_parsed_file(parsed)
        vec_index.upsert_vectors(
            [
                SymbolVectorInput(symbol_id="src/ok.py::ok_a", values=_basis_vector(16, {0: 1.0})),
                SymbolVectorInput(symbol_id="src/ok.py::ok_b", values=_basis_vector(16, {5: 1.0})),
            ]
        )
        assert store._connection is not None
        with store._connection:
            store._connection.execute(
                "DELETE FROM symbol_vectors WHERE symbol_id = 'src/ok.py::ok_a'"
            )
        vec_index.close()
        with pytest.raises(StorageError, match="missing symbol_vectors"):
            vec_index.search_vectors(_basis_vector(16, {0: 1.0}), limit=5)

    rollback_root = tmp_path / "rollback_repo"
    rollback_root.mkdir()
    with (
        SqliteIndexStore(rollback_root, settings=settings_16, clock=lambda: TIME_T1) as store,
        SqliteVectorIndex(rollback_root, settings=settings_16) as vec_index,
    ):
        store.upsert_parsed_file(parsed)
        assert store._connection is not None
        with store._connection:
            store._connection.execute(
                "CREATE TRIGGER block_embed_mark BEFORE UPDATE OF is_embedded ON symbols "
                "BEGIN SELECT RAISE(ABORT, 'disk_full'); END"
            )
        with pytest.raises(StorageError, match="disk_full"):
            vec_index.upsert_vectors(
                [SymbolVectorInput(symbol_id="src/ok.py::ok_a", values=_basis_vector(16, {0: 1.0}))]
            )
        assert vec_index.count_embedded_vectors() == 0
        assert (
            store._connection.execute("SELECT COUNT(*) FROM symbol_vectors_vec").fetchone()[0] == 0
        )
        assert store.health().embedded_symbols == 0
