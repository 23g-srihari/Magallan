"""Exhaustive tests for Step 4.3 dual-column FTS5 search, sync integrity, and locations."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from codepack.adapters.parsing.tree_sitter_parser import TreeSitterCodeParser
from codepack.adapters.storage import SqliteIndexStore
from codepack.domain.indexing import build_fts_query_plan

TIME_T1 = datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)
TIME_T2 = TIME_T1 + timedelta(minutes=5)


def test_fts_query_plan_sanitizes_operators_punctuation_and_stopwords() -> None:
    """Sanitize FTS5 operators, punctuation, and stop words -> zero syntax crashes."""
    for empty_query in ("", "   ", "???", "+++ --- :: ()"):
        assert build_fts_query_plan(empty_query) is None

    natural_plan = build_fts_query_plan("Why does SET_NX fail on reconnect?")
    assert natural_plan is not None
    assert natural_plan.strict_match == '"set_nx" AND "fail" AND "reconnect"'
    assert '"set"' in natural_plan.broad_match
    assert '"nx"' in natural_plan.broad_match

    solo_stop = build_fts_query_plan("for")
    assert solo_stop is not None
    assert solo_stop.strict_match == '"for"'

    quoted_plan = build_fts_query_plan('foo.bar("unclosed AND OR NOT * a:b C++')
    assert quoted_plan is not None
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE VIRTUAL TABLE probe USING fts5(body, content='', contentless_delete=1)")
    rows = conn.execute(
        "SELECT rowid FROM probe WHERE probe MATCH ?", (quoted_plan.strict_match,)
    ).fetchall()
    assert rows == []
    conn.close()


def test_dual_column_fts5_matches_camel_snake_acronyms_and_error_codes(tmp_path: Path) -> None:
    """Match exact constants, split camelCase words, and HTTP error codes -> ranked top hits."""
    parser = TreeSitterCodeParser()
    billing_py = (
        b"def calcInvoiceTaxRate(amount: int) -> int:\n"
        b"    return amount * 18\n\n"
        b"def handle_gateway_error(status: int) -> str:\n"
        b"    if status == 502:\n"
        b"        return 'ERR_BAD_GATEWAY'\n"
        b"    return 'OK'\n"
    )
    cache_py = (
        b"def acquire_lock(redis_client) -> bool:\n"
        b"    return redis_client.set(SET_NX=True)\n\n"
        b"def helper_note() -> str:\n"
        b"    # mentions invoice and SET_EX only\n"
        b"    return 'SET_EX'\n"
    )
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        store.upsert_parsed_file(parser.parse_file("src/billing.py", billing_py, TIME_T1))
        store.upsert_parsed_file(parser.parse_file("src/cache.py", cache_py, TIME_T1))
        store.close()

        camel_hits = store.search_symbols_fts("invoice tax")
        assert camel_hits
        assert camel_hits[0].symbol.name == "calcInvoiceTaxRate"
        assert camel_hits[0].bm25_score > 0.0

        exact_setnx = store.search_symbols_fts("SET_NX")
        assert [hit.symbol.name for hit in exact_setnx] == ["acquire_lock"]

        code_hits = store.search_symbols_fts("502")
        assert [hit.symbol.name for hit in code_hits] == ["handle_gateway_error"]

        hazard_hits = store.search_symbols_fts('C++ invoice.tax("unclosed AND OR NOT')
        assert hazard_hits[0].symbol.name == "calcInvoiceTaxRate"


def test_weighted_bm25_and_strict_and_precede_partial_matches(tmp_path: Path) -> None:
    """Rank name/path AND hits above body mentions and OR backfills -> deterministic order."""
    parser = TreeSitterCodeParser()
    auth_py = (
        b"def verify_jwt(token: str) -> bool:\n"
        b"    return token.startswith('jwt_')\n\n"
        b"def audit_login() -> str:\n"
        b"    # comment mentioning verify_jwt for logging only\n"
        b"    return 'ok'\n\n"
        b"def issue_token() -> str:\n"
        b"    return 'token'\n"
    )
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        store.upsert_parsed_file(parser.parse_file("src/auth/jwt.py", auth_py, TIME_T1))

        jwt_hits = store.search_symbols_fts("verify_jwt")
        assert [hit.symbol.name for hit in jwt_hits] == ["verify_jwt", "audit_login"]
        assert jwt_hits[0].bm25_score > jwt_hits[1].bm25_score

        backfill_hits = store.search_symbols_fts("verify token")
        assert backfill_hits[0].symbol.name == "verify_jwt"
        assert {hit.symbol.name for hit in backfill_hits} == {
            "verify_jwt",
            "audit_login",
            "issue_token",
        }
        assert backfill_hits[0].bm25_score > backfill_hits[-1].bm25_score


def test_skeletons_fts_finds_configs_and_top_level_constants(tmp_path: Path) -> None:
    """Search collapsed FileSkeletons -> finds YAML config keys and module-level constants."""
    parser = TreeSitterCodeParser()
    yaml_bytes = b"redis:\n  host: cache.internal\n  port: 6379\n"
    py_bytes = b"DEFAULT_POOL_TIMEOUT = 45\n\ndef connect() -> int:\n    return 1\n"
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        store.upsert_parsed_file(parser.parse_file("config/cache.yaml", yaml_bytes, TIME_T1))
        store.upsert_parsed_file(parser.parse_file("src/db.py", py_bytes, TIME_T1))

        yaml_hits = store.search_skeletons_fts("redis port 6379")
        assert [hit.file_skeleton.file_path for hit in yaml_hits] == ["config/cache.yaml"]

        const_hits = store.search_skeletons_fts("DEFAULT_POOL_TIMEOUT")
        assert [hit.file_skeleton.file_path for hit in const_hits] == ["src/db.py"]


def test_fts5_stays_sync_safe_across_shifts_edits_renames_and_deletes(tmp_path: Path) -> None:
    """Shift lines, edit bodies, rename casing, and delete files -> zero ghost hits remain."""
    parser = TreeSitterCodeParser()
    code_v1 = b"def alpha():\n    return LEGACY_TOKEN\n\ndef beta():\n    return KEEP_ME\n"
    code_v2 = (
        (b"\n" * 4) + b"def alpha():\n    return MODERN_TOKEN\n\ndef beta():\n    return KEEP_ME\n"
    )
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        store.upsert_parsed_file(parser.parse_file("src/App.py", code_v1, TIME_T1))
        store.upsert_parsed_file(parser.parse_file("src/App.py", code_v2, TIME_T2))
        assert store.search_symbols_fts("LEGACY_TOKEN") == ()
        assert [h.symbol.name for h in store.search_symbols_fts("MODERN_TOKEN")] == ["alpha"]
        keep_hit = store.search_symbols_fts("KEEP_ME")[0]
        assert keep_hit.symbol.start_line == 8

        store.upsert_parsed_file(parser.parse_file("src/app.py", code_v2, TIME_T2))
        assert [h.symbol.file_path for h in store.search_symbols_fts("KEEP_ME")] == ["src/app.py"]

        assert store.delete_file("src/app.py") is True
        assert store.search_symbols_fts("KEEP_ME") == ()
        assert store.search_skeletons_fts("KEEP_ME") == ()
        assert store._connection is not None
        store._connection.execute("INSERT INTO symbols_fts(symbols_fts) VALUES('integrity-check')")
        store._connection.execute(
            "INSERT INTO skeletons_fts(skeletons_fts) VALUES('integrity-check')"
        )


def test_giant_function_subblock_and_exact_code_locations(tmp_path: Path) -> None:
    """Search bottom sub-block of giant function and find_code_locations -> exact lines."""
    parser = TreeSitterCodeParser()
    lines = ["MAX_RETRIES = 7", "", "def giant_router(code: int) -> str:", "    out = 'ok'"]
    for idx in range(70):
        lines.extend([f"    if code == {idx}:", f"        out = 'step_{idx}'"])
    lines.extend(["    if code == 502:", "        return 'HTTP_502_GATEWAY'", "    return out"])
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    cfg_bytes = b"retries:\n  MAX_RETRIES: 7\n"
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        store.upsert_parsed_file(parser.parse_file("src/router.py", payload, TIME_T1))
        store.upsert_parsed_file(parser.parse_file("config/app.yaml", cfg_bytes, TIME_T1))

        deep_hits = store.search_symbols_fts("HTTP_502_GATEWAY")
        assert deep_hits
        assert deep_hits[0].symbol.part_index is not None

        locs = store.find_code_locations("HTTP_502_GATEWAY")
        assert len(locs) == 1
        assert locs[0].file_path == "src/router.py"
        assert locs[0].line_number == len(lines) - 1
        assert locs[0].symbol_id == deep_hits[0].symbol.symbol_id

        retry_locs = store.find_code_locations("MAX_RETRIES")
        assert {(loc.file_path, loc.line_number) for loc in retry_locs} == {
            ("src/router.py", 1),
            ("config/app.yaml", 2),
        }


def test_missing_db_bad_limits_and_large_symbol_batch_chunking(tmp_path: Path) -> None:
    """Return empty on missing DB, reject bad limits, and chunk >400 symbol deletes cleanly."""
    with SqliteIndexStore(tmp_path, clock=lambda: TIME_T1) as store:
        assert store.search_symbols_fts("anything") == ()
        assert store.search_skeletons_fts("anything") == ()
        assert store.find_code_locations("anything") == ()
        assert not (tmp_path / ".codepack").exists()

        for bad_limit in (0, -5, True):
            with pytest.raises(ValueError, match="limit"):
                store.search_symbols_fts("alpha", limit=bad_limit)
            with pytest.raises(ValueError, match="limit"):
                store.search_skeletons_fts("alpha", limit=bad_limit)
            with pytest.raises(ValueError, match="limit"):
                store.find_code_locations("alpha", limit=bad_limit)

        many_lines = "\n".join(f"def fn_{idx}(): return {idx}" for idx in range(460)) + "\n"
        parsed = TreeSitterCodeParser().parse_file("src/many.py", many_lines.encode(), TIME_T1)
        store.upsert_parsed_file(parsed)
        assert [h.symbol.name for h in store.search_symbols_fts("fn_455")] == ["fn_455"]
        assert store.delete_file("src/many.py") is True
        assert store.search_symbols_fts("fn_455") == ()
