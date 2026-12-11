"""Exhaustive tests for TreeSitterCodeParser, 118-language docstring stripping, and AST chunking."""

from datetime import UTC, datetime

import pytest
import tree_sitter_language_pack as tslp

from magallan import ParsingError, load_settings
from magallan.adapters.parsing import TreeSitterCodeParser
from magallan.domain.contracts import SymbolKind
from magallan.domain.parsing import (
    ALL_LANGUAGE_SPECS,
    AstBlockSpan,
    LanguageSpec,
    clean_comment_lines,
    extract_symbol_signature,
    group_ast_subblocks,
    strip_python_string_quotes,
)
from magallan.ports import CodeParser

SAMPLE_COMMENT_LINES_BY_PREFIX: dict[str, tuple[str, str]] = {
    "#": ("## Verify token signature", "Verify token signature"),
    "//": ("/// Fetch user record", "Fetch user record"),
    "/*": ("/** Parse payload safely */", "Parse payload safely"),
    "<!--": ("<!-- Render layout header -->", "Render layout header"),
    "(*": ("(* Compute modular inverse *)", "Compute modular inverse"),
    "--": ("--- Query active sessions", "Query active sessions"),
    ";": (";;; Fold sequence values", "Fold sequence values"),
    "%": ("%% Solve linear system", "Solve linear system"),
    "!": ("!! Integrate Runge-Kutta step", "Integrate Runge-Kutta step"),
}


def test_tree_sitter_parser_implements_code_parser_protocol() -> None:
    """Verify TreeSitterCodeParser satisfies CodeParser and exposes >=100 languages -> True."""
    parser = TreeSitterCodeParser()
    assert isinstance(parser, CodeParser)
    assert len(parser.supported_languages()) == len(ALL_LANGUAGE_SPECS)
    assert len(parser.supported_languages()) >= 100


@pytest.mark.parametrize("spec", ALL_LANGUAGE_SPECS, ids=lambda spec: spec.language)
def test_all_118_languages_have_valid_grammars_and_docstring_stripping(
    spec: LanguageSpec,
) -> None:
    """Check grammar and comment/quote stripping across all 118 specs -> expect clean text."""
    assert tslp.has_language(spec.grammar_name)
    for prefix in spec.profile.comment_prefixes:
        raw_comment, expected_text = SAMPLE_COMMENT_LINES_BY_PREFIX[prefix]
        assert clean_comment_lines([raw_comment], spec.profile.comment_prefixes) == expected_text
    if spec.profile.body_docstring:
        assert strip_python_string_quotes('"""Docstring ok."""') == "Docstring ok."
        assert strip_python_string_quotes("'''Alt docstring.'''") == "Alt docstring."
        assert strip_python_string_quotes('r"""Raw \\d+ rule."""') == "Raw \\d+ rule."


@pytest.mark.parametrize(
    ("raw_literal", "expected_text"),
    [
        ('"""Authenticate user."""', "Authenticate user."),
        ("'''Validate token.'''", "Validate token."),
        ('r"""Match \\w+ safely."""', "Match \\w+ safely."),
        ('f"""Dynamic note."""', "Dynamic note."),
        ('"Single line doc."', "Single line doc."),
        ("'''   \nLine one\nLine two\n'''", "Line one\nLine two"),
        ('"""unclosed', ""),
        ("x", ""),
        ('""', ""),
    ],
)
def test_strip_python_string_quotes_handles_all_quote_forms(
    raw_literal: str, expected_text: str
) -> None:
    """Strip single, triple, raw, f-string, and malformed Python quotes -> expect exact result."""
    assert strip_python_string_quotes(raw_literal) == expected_text


def test_clean_comment_lines_handles_multiline_jsdoc_and_empty_borders() -> None:
    """Normalize multi-line JSDoc blocks and discard border-only lines -> expect clean lines."""
    raw_block = ["/**", " * Authenticate incoming session.", " * @param user_id account key", " */"]
    cleaned = clean_comment_lines(raw_block, ("//", "/*"))
    assert cleaned == "Authenticate incoming session.\n@param user_id account key"


def test_parse_python_decorated_async_class_method_and_comment_fallback() -> None:
    """Parse decorated Python class, async method, and docstrings -> expect exact symbols."""
    source = (
        b"from fastapi import APIRouter\n\n"
        b"class AuthController:\n"
        b'    """Manage auth."""\n\n'
        b"    @router.post('/login')\n"
        b"    async def login(self, user_id: str) -> bool:\n"
        b'        """Verify credentials."""\n'
        b"        return bool(user_id)\n\n"
        b"# Build fallback helper.\n"
        b"def helper() -> int:\n"
        b"    return 1\n"
    )
    parsed = TreeSitterCodeParser().parse_file("src\\auth.py", source, datetime.now(UTC))
    assert parsed.is_partial is False
    assert parsed.parse_errors == 0
    by_name = {chunk.qualified_name: chunk for chunk in parsed.symbols}
    assert set(by_name) == {"AuthController", "AuthController.login", "helper"}
    assert by_name["AuthController"].kind == SymbolKind.CLASS
    assert by_name["AuthController"].docstring == "Manage auth."
    assert by_name["AuthController.login"].kind == SymbolKind.METHOD
    assert "@router.post('/login')" in by_name["AuthController.login"].signature
    assert by_name["AuthController.login"].docstring == "Verify credentials."
    assert by_name["helper"].kind == SymbolKind.FUNCTION
    assert by_name["helper"].docstring == "Build fallback helper."


def test_parse_typescript_go_and_rust_multi_language_symbols() -> None:
    """Extract classes, structs, interfaces, and methods across TS, Go, and Rust -> exact specs."""
    parser = TreeSitterCodeParser()
    now = datetime.now(UTC)

    ts_source = (
        b"/** User payload */\n"
        b"export interface UserDto { id: string }\n"
        b"export const fetchUser = async (id: string): Promise<string> => {\n"
        b"    return id;\n"
        b"};\n"
    )
    ts_parsed = parser.parse_file("web/api.ts", ts_source, now)
    ts_map = {chunk.qualified_name: chunk for chunk in ts_parsed.symbols}
    assert ts_map["UserDto"].kind == SymbolKind.INTERFACE
    assert ts_map["UserDto"].docstring == "User payload"
    assert ts_map["fetchUser"].kind == SymbolKind.FUNCTION

    go_source = (
        b"package auth\n"
        b"type TokenStore struct { secret string }\n"
        b"func IssueToken(id string) string { return id }\n"
    )
    go_parsed = parser.parse_file("pkg/store.go", go_source, now)
    go_map = {chunk.qualified_name: chunk for chunk in go_parsed.symbols}
    assert go_map["TokenStore"].kind == SymbolKind.STRUCT
    assert go_map["IssueToken"].kind == SymbolKind.FUNCTION

    rust_source = (
        b"/// Session store.\n"
        b"pub struct Cache { size: usize }\n"
        b"impl Cache {\n"
        b"    /// Return size.\n"
        b"    pub fn len(&self) -> usize { self.size }\n"
        b"}\n"
    )
    rust_parsed = parser.parse_file("src/cache.rs", rust_source, now)
    rust_map = {chunk.symbol_id: chunk for chunk in rust_parsed.symbols}
    assert rust_map["src/cache.rs::Cache"].kind == SymbolKind.STRUCT
    assert rust_map["src/cache.rs::Cache"].docstring == "Session store."
    assert "src/cache.rs::Cache#2" not in rust_map
    assert rust_map["src/cache.rs::Cache.len"].kind == SymbolKind.METHOD
    assert rust_map["src/cache.rs::Cache.len"].docstring == "Return size."


def test_utf8_emojis_above_function_never_shift_extracted_bytes() -> None:
    """Place multi-byte UTF-8 emojis above Python function -> expect exact intact slice."""
    source = (
        "# \U0001f680 Rocket auth module with \u00e9 accents and \u4e2d\u6587 text\n"
        "def verify_pin(pin: int) -> bool:\n"
        '    """Validate PIN."""\n'
        "    return pin == 1234\n"
    ).encode()
    parsed = TreeSitterCodeParser().parse_file("src/pin.py", source, datetime.now(UTC))
    assert len(parsed.symbols) == 1
    chunk = parsed.symbols[0]
    assert chunk.name == "verify_pin"
    assert chunk.signature == "def verify_pin(pin: int) -> bool:"
    assert chunk.docstring == "Validate PIN."
    assert chunk.start_line == 2
    assert chunk.end_line == 4


def test_duplicate_names_and_line_shift_immunity() -> None:
    """Verify duplicate file symbols get #2 IDs and line shifts keep hashes -> identical hashes."""
    parser = TreeSitterCodeParser()
    now = datetime.now(UTC)
    base_code = (
        b"def check(x: int) -> bool:\n    return x > 0\n\n"
        b"def check(y: str) -> bool:\n    return bool(y)\n"
    )
    shifted_code = b"\n" * 10 + base_code
    base_parsed = parser.parse_file("src/dup.py", base_code, now)
    shifted_parsed = parser.parse_file("src/dup.py", shifted_code, now)

    assert [s.symbol_id for s in base_parsed.symbols] == [
        "src/dup.py::check",
        "src/dup.py::check#2",
    ]
    assert [s.content_hash for s in base_parsed.symbols] == [
        s.content_hash for s in shifted_parsed.symbols
    ]
    assert shifted_parsed.symbols[0].start_line == base_parsed.symbols[0].start_line + 10


def test_giant_function_splits_along_ast_blocks_with_parent_link() -> None:
    """Split >symbol_max_tokens function into bounded AST parts -> parent summary resolves."""
    settings = load_settings({"symbol_max_tokens": 80})
    parser = TreeSitterCodeParser(settings=settings)
    blocks = "\n".join(
        f"    if step == {idx}:\n        total += {idx} * 10\n        audit_log('step', total)"
        for idx in range(18)
    )
    giant_source = (
        f"def process_order(step: int, total: int) -> int:\n"
        f'    """Process multi-step order."""\n'
        f"{blocks}\n"
        f"    return total\n"
    ).encode()

    parsed = parser.parse_file("src/orders.py", giant_source, datetime.now(UTC))
    by_id = {sym.symbol_id: sym for sym in parsed.symbols}
    parts = [sym for sym in parsed.symbols if sym.part_index is not None]
    assert len(parts) >= 3
    parent = by_id["src/orders.py::process_order"]
    assert parent.part_count == len(parts)
    for part in parts:
        assert part.name == "process_order"
        assert part.parent_symbol_id == parent.symbol_id
        assert part.signature == "def process_order(step: int, total: int) -> int:"
        assert part.docstring == "Process multi-step order."
        assert part.qualified_name.startswith("process_order#part_")
        assert part.token_count <= 80


def test_group_ast_subblocks_edge_cases() -> None:
    """Verify pure block grouping handles empty, giant blocks, and invalid limits -> exact spans."""
    assert group_ast_subblocks([], 100) == []
    spans = [
        AstBlockSpan(0, 20, 1, 2, 30),
        AstBlockSpan(21, 50, 3, 5, 40),
        AstBlockSpan(51, 200, 6, 15, 250),
        AstBlockSpan(201, 240, 16, 18, 25),
    ]
    assert group_ast_subblocks(spans, 80) == [(0, 50, 1, 5), (51, 200, 6, 15), (201, 240, 16, 18)]
    with pytest.raises(ValueError, match="max_tokens"):
        group_ast_subblocks(spans, 0)
    with pytest.raises(ValueError, match="max_tokens"):
        group_ast_subblocks(spans, True)
    assert extract_symbol_signature("", None) == ""


def test_malformed_syntax_and_deep_nesting_do_not_crash() -> None:
    """Recover partial AST on broken code and 1500-level deep nesting -> expect valid recovery."""
    parser = TreeSitterCodeParser()
    now = datetime.now(UTC)

    broken_py = (
        b"def broken(x: int) -> int:\n    return 1 +\n\ndef valid_fn() -> int:\n    return 42\n"
    )
    broken_parsed = parser.parse_file("src/broken.py", broken_py, now)
    assert broken_parsed.is_partial is True
    assert broken_parsed.parse_errors >= 1
    assert any(chunk.name == "valid_fn" for chunk in broken_parsed.symbols)

    deep_nesting = b"def deep() -> int:\n    return " + b"(" * 1500 + b"1" + b")" * 1500 + b"\n"
    deep_parsed = parser.parse_file("src/deep.py", deep_nesting, now)
    parents = [chunk for chunk in deep_parsed.symbols if chunk.part_index is None]
    assert len(parents) == 1
    assert parents[0].name == "deep"
    assert all(chunk.token_count <= 400 for chunk in deep_parsed.symbols)


def test_deep_c_function_pointer_declarator_unwraps_cleanly() -> None:
    """Unwrap >6 nested C pointer/array declarators -> expect exact 'fn' identifier."""
    c_source = b"int (*(*(*(*(*(*(*fn)(int))[2])[3])[4])[5])[6])[7]() { return 0; }\n"
    parsed = TreeSitterCodeParser().parse_file("src/deep_ptr.c", c_source, datetime.now(UTC))
    assert len(parsed.symbols) == 1
    assert parsed.symbols[0].name == "fn"
    assert parsed.symbols[0].kind == SymbolKind.FUNCTION
    assert "{ ... }" in parsed.file_skeleton.skeleton_text


def test_malformed_utf8_and_comment_only_files_produce_zero_noise() -> None:
    """Handle invalid UTF-8 bytes and comment-only files safely -> expect intact parse, 0 noise."""
    parser = TreeSitterCodeParser()
    now = datetime.now(UTC)

    bad_utf8 = b"# \xff\xfe\xfd header\ndef healthy() -> int:\n    return 7\n"
    parsed_bad = parser.parse_file("src/bad_utf8.py", bad_utf8, now)
    assert [sym.qualified_name for sym in parsed_bad.symbols] == ["healthy"]
    assert parsed_bad.diagnostics.encoding_fallback is True
    assert parsed_bad.is_partial is True

    comments_only = b"# just a note\n# second line\n"
    parsed_comments = parser.parse_file("src/comments.py", comments_only, now)
    assert parsed_comments.symbols == ()
    assert parsed_comments.edges == ()
    assert parsed_comments.parse_errors == 0


def test_haskell_purescript_ocaml_and_dart_emit_zero_duplicate_or_type_noise() -> None:
    """Reject signature arrow noise and wrapper duplicates in HS, PS, OCaml, Dart -> exact."""
    parser = TreeSitterCodeParser()
    now = datetime.now(UTC)

    hs_source = (
        b"module Main where\n"
        b"data Point = Point Int Int\n"
        b"add :: Int -> Int -> Int\n"
        b"add a b = helper a b\n"
    )
    hs_parsed = parser.parse_file("src/Main.hs", hs_source, now)
    assert [sym.qualified_name for sym in hs_parsed.symbols] == ["Point", "add"]

    ps_source = (
        b"module Main where\n"
        b"data Point = Point Int Int\n"
        b"add :: Int -> Int -> Int\n"
        b"add a b = helper a b\n"
    )
    ps_parsed = parser.parse_file("src/Main.purs", ps_source, now)
    assert [sym.qualified_name for sym in ps_parsed.symbols] == ["Point", "add"]

    ml_source = b"module Inner = struct\n  let add a b = helper a b\nend\n"
    ml_parsed = parser.parse_file("src/inner.ml", ml_source, now)
    assert [sym.qualified_name for sym in ml_parsed.symbols] == ["Inner", "Inner.add"]

    dart_source = (
        b"class Base {}\nclass App extends Base implements IRun { void run() { helper(); } }\n"
    )
    dart_parsed = parser.parse_file("lib/app.dart", dart_source, now)
    assert [sym.qualified_name for sym in dart_parsed.symbols] == ["Base", "App", "App.run"]
    assert dart_parsed.symbols[2].body == "void run() { helper(); }"
    assert "void run() { ... }" in dart_parsed.file_skeleton.skeleton_text


@pytest.mark.parametrize(
    ("file_path", "payload"),
    [
        (".env", b"API_KEY=secret\n"),
        ("assets/image.bin", b"abc\x00def"),
        ("notes.txt", b"plain notes"),
        ("src/huge.py", b"x = 1\n" * 400),
    ],
)
def test_parser_rejects_secrets_binary_unknown_and_oversized_files(
    file_path: str, payload: bytes
) -> None:
    """Reject .env secrets, NUL bytes, unknown files, and oversized payloads -> ParsingError."""
    settings = load_settings({"max_file_bytes": 1024})
    parser = TreeSitterCodeParser(settings=settings)
    with pytest.raises(ParsingError):
        parser.parse_file(file_path, payload, datetime.now(UTC))
