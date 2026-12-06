"""End-to-end Step 4.3 FTS5 indexing and search verification across all 118 languages."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from codepack.adapters.parsing import TreeSitterCodeParser
from codepack.adapters.storage import SqliteIndexStore
from codepack.domain.indexing import build_fts_query_plan
from codepack.domain.parsing import ALL_LANGUAGE_SPECS, LanguageSpec
from tests.test_all_languages_matrix import LANGUAGE_CASES, _sample_file_path

FIXED_NOW = datetime(2026, 12, 6, 13, 10, 0, tzinfo=UTC)


def _pick_searchable_symbol_query(symbol_names: list[str]) -> str | None:
    for candidate in symbol_names:
        if build_fts_query_plan(candidate) is not None:
            return candidate
    return None


def _pick_searchable_skeleton_query(skeleton_text: str) -> str | None:
    for line in skeleton_text.splitlines():
        plan = build_fts_query_plan(line)
        if plan is not None and plan.search_terms:
            return plan.search_terms[0]
    return None


@pytest.mark.parametrize("spec", ALL_LANGUAGE_SPECS, ids=lambda spec: spec.language)
def test_all_118_languages_index_and_search_via_fts5(spec: LanguageSpec, tmp_path: Path) -> None:
    """Index each of the 118 languages into SQLite FTS5 -> searchable cleanly via symbols/skeletons."""
    case = LANGUAGE_CASES[spec.language]
    file_path = f"{spec.language}/{_sample_file_path(spec)}"
    parsed = TreeSitterCodeParser().parse_file(file_path, case.source.encode("utf-8"), FIXED_NOW)

    with SqliteIndexStore(tmp_path, clock=lambda: FIXED_NOW) as store:
        sync_res = store.upsert_parsed_file(parsed)
        assert sync_res.was_unchanged is False
        assert store.get_file_skeleton(file_path) == parsed.file_skeleton

        skel_query = _pick_searchable_skeleton_query(parsed.file_skeleton.skeleton_text)
        if skel_query is not None:
            skel_hits = store.search_skeletons_fts(skel_query)
            assert any(h.file_skeleton.file_path == file_path for h in skel_hits), (
                f"{spec.language}: skeleton query {skel_query!r} returned zero matches"
            )

        sym_query = _pick_searchable_symbol_query([sym.name for sym in parsed.symbols])
        if sym_query is not None:
            sym_hits = store.search_symbols_fts(sym_query)
            assert any(h.symbol.file_path == file_path for h in sym_hits), (
                f"{spec.language}: symbol query {sym_query!r} returned zero matches"
            )
            locs = store.find_code_locations(sym_query)
            assert any(loc.file_path == file_path for loc in locs)


def test_all_118_languages_coexist_and_search_in_single_database(tmp_path: Path) -> None:
    """Store all 118 languages in one DB, search across them, delete one -> FTS integrity holds."""
    parser = TreeSitterCodeParser()
    indexed_targets: list[tuple[str, str, str]] = []
    with SqliteIndexStore(tmp_path, clock=lambda: FIXED_NOW) as store:
        for spec in ALL_LANGUAGE_SPECS:
            case = LANGUAGE_CASES[spec.language]
            file_path = f"{spec.language}/{_sample_file_path(spec)}"
            parsed = parser.parse_file(file_path, case.source.encode("utf-8"), FIXED_NOW)
            store.upsert_parsed_file(parsed)
            sym_query = _pick_searchable_symbol_query([sym.name for sym in parsed.symbols])
            if sym_query is not None:
                indexed_targets.append((file_path, sym_query, spec.language))

        assert store.health().total_files == 118
        for file_path, sym_query, language_key in indexed_targets:
            hits = store.search_symbols_fts(f"{sym_query} {language_key}", limit=20)
            assert any(hit.symbol.file_path == file_path for hit in hits), (
                f"Combined 118-lang DB failed to find {sym_query!r} for {file_path}"
            )

        first_path, _first_query, _first_lang = indexed_targets[0]
        assert store.delete_file(first_path) is True
        assert store.health().total_files == 117
        assert store._connection is not None
        store._connection.execute("INSERT INTO symbols_fts(symbols_fts) VALUES('integrity-check')")
        store._connection.execute(
            "INSERT INTO skeletons_fts(skeletons_fts) VALUES('integrity-check')"
        )
