"""End-to-end Tree-sitter -> AST calls -> Smart Short-Card tests across all 118 native languages."""

from datetime import UTC, datetime

import pytest

from magallan.adapters.parsing import TreeSitterCodeParser
from magallan.domain.contracts import EdgeKind, SymbolChunk, SymbolKind, build_symbol_id
from magallan.domain.parsing import ALL_LANGUAGE_SPECS, LanguageSpec
from magallan.domain.retrieval import format_symbol_embedding_text
from tests.test_all_languages_matrix import LANGUAGE_CASES

FIXED_TIMESTAMP = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)


def _sample_file_path(spec: LanguageSpec) -> str:
    if spec.filenames:
        return f"src/{spec.filenames[0]}"
    if spec.extensions:
        return f"src/sample{spec.extensions[0]}"
    return "src/script"


def _file_fallback_symbol(
    spec: LanguageSpec,
    file_path: str,
    file_hash: str,
    raw_source: str,
) -> SymbolChunk:
    first_line = next((line.strip() for line in raw_source.splitlines() if line.strip()), file_path)
    return SymbolChunk(
        symbol_id=build_symbol_id(file_path, file_path),
        file_path=file_path,
        language=spec.language,
        kind=SymbolKind.SECTION,
        name=file_path.rsplit("/", maxsplit=1)[-1],
        qualified_name=file_path,
        signature=first_line,
        docstring="",
        body=raw_source,
        start_line=1,
        end_line=max(1, len(raw_source.splitlines())),
        content_hash=file_hash,
        token_count=max(1, len(raw_source.split())),
    )


@pytest.mark.parametrize("spec", ALL_LANGUAGE_SPECS, ids=lambda spec: spec.language)
def test_real_treesitter_to_short_card_across_all_118_languages(spec: LanguageSpec) -> None:
    """Parse real native code for each of 118 languages and verify Short-Card generation."""
    source_case = LANGUAGE_CASES[spec.language]
    file_path = _sample_file_path(spec)
    parsed = TreeSitterCodeParser().parse_file(
        file_path, source_case.source.encode("utf-8"), FIXED_TIMESTAMP
    )
    calls_by_source: dict[str, list[str]] = {}
    for edge in parsed.edges:
        if edge.kind == EdgeKind.CALLS:
            calls_by_source.setdefault(edge.source_symbol, []).append(edge.target_name)

    targets = parsed.symbols or (
        _file_fallback_symbol(spec, file_path, parsed.file_skeleton.file_hash, source_case.source),
    )
    for symbol in targets:
        calls_hint = tuple(
            calls_by_source.get(symbol.qualified_name)
            or calls_by_source.get(symbol.name)
            or calls_by_source.get(symbol.symbol_id)
            or ()
        )
        card = format_symbol_embedding_text(symbol, max_chars=400, calls_hint=calls_hint)
        assert 0 < len(card) <= 400
        assert f"Language: {spec.language}\n" in card
        assert "File: " in card
        assert f"Symbol: {symbol.qualified_name} ({symbol.kind.value})" in card
        assert "Signature: " in card


def test_live_chaotic_rust_python_ts_cards_clean_signatures_and_turbofish() -> None:
    """Strip Rust /// lines from Signature: and extract turbofish decode::<T> calls cleanly."""
    rust_code = (
        "impl TokenVault {\n"
        "    /// Decode session token, e.g. Ed25519 v3 frames, once.\n"
        "    ///\n"
        "    /// # Errors\n"
        "    /// Returns EmptyToken when blank.\n"
        "    #[inline]\n"
        "    pub fn decode_session(&self, raw_token: &str) -> Result<Claims, VaultError> {\n"
        '        tracing::info!("decoding");\n'
        "        if raw_token.is_empty() {\n"
        "            return Err(VaultError::EmptyToken);\n"
        "        }\n"
        "        let parsed = self.ring.decode::<Claims>(raw_token);\n"
        "        verify_checksum(parsed)\n"
        "    }\n"
        "}\n"
    )
    parsed = TreeSitterCodeParser().parse_file(
        "src/store/token_vault.rs", rust_code.encode("utf-8"), FIXED_TIMESTAMP
    )
    fn = next(sym for sym in parsed.symbols if sym.name == "decode_session")
    calls = tuple(
        edge.target_name
        for edge in parsed.edges
        if edge.kind == EdgeKind.CALLS and edge.source_symbol == fn.qualified_name
    )
    card = format_symbol_embedding_text(fn, max_chars=400, calls_hint=calls)
    assert len(card) <= 400
    sig_line = next(line for line in card.splitlines() if line.startswith("Signature: "))
    assert "/// " not in sig_line
    assert "#[inline] pub fn decode_session" in sig_line
    assert "Docstring: Decode session token, e.g. Ed25519 v3 frames, once." in card
    assert "Calls: is_empty, decode, verify_checksum" in card
    assert "<Claims>" not in card
    assert "Errors: EmptyToken" in card
