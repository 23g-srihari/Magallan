"""Four-gate 118-language AST matrix verifying parse accuracy, symbols, skeletons, and edges."""

from datetime import UTC, datetime

import pytest

from codepack.adapters.parsing import TreeSitterCodeParser
from codepack.domain.parsing import ALL_LANGUAGE_SPECS, LanguageSpec, supported_languages
from tests.matrix_cases_core import CORE_MATRIX_CASES
from tests.matrix_cases_mid import MID_MATRIX_CASES
from tests.matrix_cases_secondary import SECONDARY_MATRIX_CASES
from tests.matrix_models import LanguageMatrixCase

FIXED_TIMESTAMP = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)

LANGUAGE_CASES: dict[str, LanguageMatrixCase] = {
    **CORE_MATRIX_CASES,
    **MID_MATRIX_CASES,
    **SECONDARY_MATRIX_CASES,
}


def _sample_file_path(spec: LanguageSpec) -> str:
    if spec.filenames:
        return f"src/{spec.filenames[0]}"
    if spec.extensions:
        return f"src/sample{spec.extensions[0]}"
    return "src/script"


def test_matrix_covers_exact_118_languages() -> None:
    """Verify the 4-gate integration matrix covers every single registered language -> 118."""
    assert len(LANGUAGE_CASES) == len(ALL_LANGUAGE_SPECS) == 118
    assert set(LANGUAGE_CASES) == supported_languages()


@pytest.mark.parametrize("spec", ALL_LANGUAGE_SPECS, ids=lambda spec: spec.language)
def test_all_118_languages_pass_four_parser_gates(spec: LanguageSpec) -> None:
    """Assert zero parse errors, symbols, body collapse, and edges across 118 languages -> pass."""
    case = LANGUAGE_CASES[spec.language]
    file_path = _sample_file_path(spec)
    parsed = TreeSitterCodeParser().parse_file(
        file_path, case.source.encode("utf-8"), FIXED_TIMESTAMP
    )

    assert parsed.file_skeleton.language == spec.language
    assert parsed.parse_errors == 0
    assert parsed.is_partial is False

    symbol_names = {sym.qualified_name for sym in parsed.symbols} | {
        sym.name for sym in parsed.symbols
    }
    symbol_kinds = {sym.kind for sym in parsed.symbols}
    for expected_name in case.expected_symbols:
        assert expected_name in symbol_names, (
            f"{spec.language}: missing symbol {expected_name!r}, got {symbol_names}"
        )
    for forbidden_name in case.forbidden_symbols:
        assert forbidden_name not in symbol_names, (
            f"{spec.language}: noisy symbol {forbidden_name!r} in {symbol_names}"
        )
    for forbidden_kind in case.forbidden_kinds:
        assert forbidden_kind not in symbol_kinds, (
            f"{spec.language}: unexpected kind {forbidden_kind!r} in {symbol_kinds}"
        )

    if case.expect_collapse:
        assert "..." in parsed.file_skeleton.skeleton_text, (
            f"{spec.language}: expected collapse in:\n{parsed.file_skeleton.skeleton_text}"
        )

    actual_edges = {(edge.kind, edge.target_name) for edge in parsed.edges}
    for expected_edge in case.expected_edges:
        assert expected_edge in actual_edges, (
            f"{spec.language}: missing edge {expected_edge!r}, got {actual_edges}"
        )
    for forbidden_edge in case.forbidden_edges:
        assert forbidden_edge not in actual_edges, (
            f"{spec.language}: noisy edge {forbidden_edge!r} in {actual_edges}"
        )
