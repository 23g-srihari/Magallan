"""Exhaustive end-to-end FTS5 verification across all 118 registered CodePack languages."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from codepack.adapters.parsing.tree_sitter_parser import TreeSitterCodeParser
from codepack.adapters.storage import SqliteIndexStore
from codepack.domain.indexing import build_fts_query_plan
from codepack.domain.parsing import ALL_LANGUAGE_SPECS, LanguageSpec
from tests.test_all_languages_matrix import LANGUAGE_CASES

FIXED_NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)


def _sample_file_path(spec: LanguageSpec) -> str:
    if spec.extensions:
        return f"sample{spec.extensions[0]}"
    if spec.filenames:
        return spec.filenames[0]
    return f"{spec.language}.txt"


def _pick_searchable_term(raw_text: str) -> str | None:
    plan = build_fts_query_plan(raw_text)
    if plan is not None and plan.search_terms:
        return plan.search_terms[0]
    return None


@pytest.mark.parametrize("spec", ALL_LANGUAGE_SPECS, ids=lambda spec: spec.language)
def test_all_118_languages_index_and_search_via_fts5(spec: LanguageSpec, tmp_path: Path) -> None:
    """Index each of the 118 languages into FTS5 -> searchable via symbols or skeletons."""
    case = LANGUAGE_CASES[spec.language]
    file_path = f"{spec.language}/{_sample_file_path(spec)}"
    parsed = TreeSitterCodeParser().parse_file(file_path, case.source.encode("utf-8"), FIXED_NOW)

    with SqliteIndexStore(tmp_path, clock=lambda: FIXED_NOW) as store:
        sync_res = store.upsert_parsed_file(parsed)
        assert sync_res.was_unchanged is False
        assert store.get_file_skeleton(file_path) == parsed.file_skeleton

        skel_term = _pick_searchable_term(parsed.file_skeleton.skeleton_text)
        assert skel_term is not None
        skel_hits = store.search_skeletons_fts(skel_term, limit=5)
        assert [hit.file_skeleton.file_path for hit in skel_hits] == [file_path]

        if parsed.symbols:
            first_sym = parsed.symbols[0]
            sym_term = _pick_searchable_term(first_sym.qualified_name) or _pick_searchable_term(
                first_sym.body
            )
            assert sym_term is not None
            sym_hits = store.search_symbols_fts(sym_term, limit=5)
            assert any(hit.symbol.file_path == file_path for hit in sym_hits)

        loc_hits = store.find_code_locations(skel_term, limit=10)
        assert any(loc.file_path == file_path for loc in loc_hits)


def test_all_118_languages_coexist_and_search_in_single_database(tmp_path: Path) -> None:
    """Index all 118 languages into one SQLite DB -> every language returns its exact match."""
    parser = TreeSitterCodeParser()
    expected_targets: list[tuple[str, str, bool]] = []

    with SqliteIndexStore(tmp_path, clock=lambda: FIXED_NOW) as store:
        for spec in ALL_LANGUAGE_SPECS:
            case = LANGUAGE_CASES[spec.language]
            file_path = f"langs/{spec.language}/{_sample_file_path(spec)}"
            parsed = parser.parse_file(file_path, case.source.encode("utf-8"), FIXED_NOW)
            store.upsert_parsed_file(parsed)
            if parsed.symbols:
                sym = parsed.symbols[0]
                term = _pick_searchable_term(sym.qualified_name) or _pick_searchable_term(sym.body)
                assert term is not None
                expected_targets.append((file_path, f"{term} {spec.language}", True))
            else:
                term = _pick_searchable_term(parsed.file_skeleton.skeleton_text)
                assert term is not None
                expected_targets.append((file_path, f"{term} {spec.language}", False))

        assert store.health().total_files == 118
        for file_path, query_text, has_symbols in expected_targets:
            if has_symbols:
                sym_hits = store.search_symbols_fts(query_text, limit=25)
                assert any(hit.symbol.file_path == file_path for hit in sym_hits)
            else:
                skel_hits = store.search_skeletons_fts(query_text, limit=25)
                assert any(hit.file_skeleton.file_path == file_path for hit in skel_hits)
