"""Adversarial safety tests for caps, recursion, BOM encoding, concurrency, and giant splits."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest

from magallan import EncodingError, ParsingError, UnsupportedLanguageError, load_settings
from magallan.adapters.parsing import TreeSitterCodeParser
from magallan.adapters.parsing.dependency_extractor import MAX_EDGES_PER_FILE
from magallan.adapters.parsing.tree_sitter_parser import MAX_SYMBOLS_PER_FILE
from magallan.adapters.tokens import TiktokenCounter
from magallan.domain.contracts import EdgeKind

FIXED_NOW = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)


def test_symbol_cap_surfaces_explicit_truncation_diagnostics() -> None:
    """Parse 2050 Python functions -> expect exact 2000 cap and symbols_truncated=True."""
    source = "\n".join(f"def fn_{idx}():\n    return {idx}" for idx in range(2050)).encode("utf-8")
    parsed = TreeSitterCodeParser().parse_file("src/many_syms.py", source, FIXED_NOW)
    assert len(parsed.symbols) == MAX_SYMBOLS_PER_FILE
    assert parsed.diagnostics.symbols_truncated is True
    assert parsed.is_partial is True
    assert "symbols_truncated" in parsed.diagnostics.partial_reasons


def test_single_statement_edge_cap_and_pre_cap_deduplication() -> None:
    """Emit 2500 names in one import and leading duplicates -> bounded <=2000 + truncated flag."""
    names = ", ".join(f"item_{idx}" for idx in range(2500))
    source = f"from pkg import {names}\n".encode()
    parsed = TreeSitterCodeParser().parse_file("src/giant_import.py", source, FIXED_NOW)
    assert len(parsed.edges) == MAX_EDGES_PER_FILE
    assert parsed.diagnostics.edges_truncated is True
    assert parsed.is_partial is True

    dup_calls = "\n".join(["helper()"] * 500 + [f"unique_{idx}()" for idx in range(1900)])
    dup_parsed = TreeSitterCodeParser().parse_file(
        "src/dup_calls.py", dup_calls.encode("utf-8"), FIXED_NOW
    )
    call_edges = [edge for edge in dup_parsed.edges if edge.kind == EdgeKind.CALLS]
    assert len(call_edges) == 1901
    assert dup_parsed.diagnostics.edges_truncated is False


def test_giant_list_and_deep_nested_ifs_split_strictly_within_token_cap() -> None:
    """Split oversized list and 60 nested JS ifs with TiktokenCounter -> every part <= cap."""
    counter = TiktokenCounter()
    py_settings = load_settings({"symbol_max_tokens": 64})
    py_parser = TreeSitterCodeParser(settings=py_settings, token_counter=counter)
    items = ",\n    ".join(f'"entry_{idx}"' for idx in range(600))
    py_source = f"def load_items() -> list[str]:\n    return [\n    {items}\n    ]\n".encode()
    py_parsed = py_parser.parse_file("src/big_list.py", py_source, FIXED_NOW)
    assert len(py_parsed.symbols) >= 4
    by_id = {sym.symbol_id: sym for sym in py_parsed.symbols}
    assert "src/big_list.py::load_items" in by_id
    for sym in py_parsed.symbols:
        assert sym.token_count <= 64
        assert counter.count_tokens(sym.body) == sym.token_count
        if sym.parent_symbol_id is not None:
            assert sym.parent_symbol_id in by_id

    js_settings = load_settings({"symbol_max_tokens": 80})
    js_parser = TreeSitterCodeParser(settings=js_settings, token_counter=counter)
    js_source = (
        "function deepDecision(flag) {\n"
        + ("  if (flag) {\n" * 60)
        + "    auditStep();\n"
        + ("  }\n" * 60)
        + "}\n"
    ).encode("utf-8")
    js_parsed = js_parser.parse_file("src/decision.js", js_source, FIXED_NOW)
    assert len(js_parsed.symbols) >= 3
    for sym in js_parsed.symbols:
        assert sym.token_count <= 80


def test_3500_nested_c_braces_do_not_raise_recursion_error() -> None:
    """Parse 3500 nested C braces -> expect clean iterative parse without RecursionError."""
    c_source = b"void deep_scope() {\n" + b"{" * 3500 + b" int x = 1; " + b"}" * 3500 + b"\n}\n"
    parsed = TreeSitterCodeParser().parse_file("src/deep_braces.c", c_source, FIXED_NOW)
    assert any(sym.name == "deep_scope" for sym in parsed.symbols)


def test_utf16le_bom_and_binary_zip_mlx_and_shield_prefix_handling() -> None:
    """Decode UTF-16LE BOM scripts, reject .mlx archives, and use Python '#' shield header."""
    ps_text = "function Deploy-App {\n    Write-Output 'ok'\n}\n"
    ps_utf16 = b"\xff\xfe" + ps_text.encode("utf-16-le")
    ps_parsed = TreeSitterCodeParser().parse_file("scripts/deploy.ps1", ps_utf16, FIXED_NOW)
    assert [sym.name for sym in ps_parsed.symbols] == ["Deploy-App"]
    assert ps_parsed.diagnostics.encoding_used == "utf-16-le"
    assert ps_parsed.diagnostics.encoding_fallback is False
    assert ps_parsed.is_partial is False

    with pytest.raises(EncodingError):
        TreeSitterCodeParser().parse_file("bad.ps1", b"\xff\xfe\x00\xd8", FIXED_NOW)
    with pytest.raises(UnsupportedLanguageError):
        TreeSitterCodeParser().parse_file("script.mlx", b"PK\x03\x04dummy", FIXED_NOW)
    with pytest.raises(ParsingError) as exc_info:
        TreeSitterCodeParser().parse_file("../outside.py", b"x = 1\n", FIXED_NOW)
    assert exc_info.value.code == "invalid_path"

    minified_py = b"def f(a):\n    return " + b"+".join([b"1"] * 1200)
    min_parsed = TreeSitterCodeParser().parse_file("min.py", minified_py, FIXED_NOW)
    assert min_parsed.file_skeleton.skeleton_text.startswith("# [Magallan minified-file shield]")


def test_concurrent_thread_pool_parsing_is_thread_safe_and_deterministic() -> None:
    """Parse Python, TS, Rust, and C across 6 worker threads -> identical deterministic outputs."""
    parser = TreeSitterCodeParser()
    samples = [
        ("src/a.py", b"def alpha(x: int) -> int:\n    return x + 1\n"),
        ("src/b.ts", b"export function beta(id: string): string { return id; }\n"),
        ("src/c.rs", b"pub fn gamma() -> i32 { 42 }\n"),
        ("src/d.c", b"int delta(int n) { return n * 2; }\n"),
    ]
    baseline = {path: parser.parse_file(path, code, FIXED_NOW) for path, code in samples}
    assert all(parsed.diagnostics.grammar_version for parsed in baseline.values())

    def _worker(entry: tuple[str, bytes]) -> tuple[str, list[str], str]:
        path, code = entry
        parsed = parser.parse_file(path, code, FIXED_NOW)
        return path, [s.symbol_id for s in parsed.symbols], parsed.file_skeleton.skeleton_text

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_worker, samples * 8))

    for path, sym_ids, skeleton_text in results:
        assert sym_ids == [s.symbol_id for s in baseline[path].symbols]
        assert skeleton_text == baseline[path].file_skeleton.skeleton_text
