"""End-to-end verification tests for Wave 4 language disambiguation and symbol/edge accuracy."""

from datetime import UTC, datetime

import pytest

from codepack import ParsingError
from codepack.adapters.parsing import TreeSitterCodeParser
from codepack.domain.contracts import EdgeKind, SymbolKind
from codepack.domain.parsing import detect_language
from codepack.domain.tokenization import compute_symbol_hash

FIXED_TIMESTAMP = datetime(2026, 4, 1, 9, 0, tzinfo=UTC)


def test_go_receiver_methods_qualify_struct_name_and_edges() -> None:
    """Qualify Go receiver methods as Receiver.Method and keep method edge sources intact."""
    source = (
        b"package billing\n\n"
        b"type User struct { name string }\n"
        b"type Order struct { id int }\n"
        b"type Box[T any] struct { val T }\n\n"
        b"func (u *User) Save() {\n    validateUser()\n}\n"
        b"func (o *Order) Save() {\n    validateOrder()\n}\n"
        b"func (b Box[T]) Get() T {\n    return b.val\n}\n"
    )
    parsed = TreeSitterCodeParser().parse_file("pkg/store.go", source, FIXED_TIMESTAMP)
    by_qname = {sym.qualified_name: sym for sym in parsed.symbols}
    assert by_qname["User.Save"].kind == SymbolKind.METHOD
    assert by_qname["Order.Save"].kind == SymbolKind.METHOD
    assert by_qname["Box.Get"].kind == SymbolKind.METHOD
    call_edges = {
        (edge.source_symbol, edge.target_name)
        for edge in parsed.edges
        if edge.kind == EdgeKind.CALLS
    }
    assert ("User.Save", "validateUser") in call_edges
    assert ("Order.Save", "validateOrder") in call_edges


def test_nested_functions_inside_functions_stay_function_kind() -> None:
    """Classify nested helper functions as FUNCTION while direct class methods stay METHOD."""
    py_source = (
        b"def outer(items):\n"
        b"    INNER_LOCAL = 1\n"
        b"    def inner(x):\n"
        b"        return x + INNER_LOCAL\n"
        b"    return inner(items)\n\n"
        b"class Service:\n"
        b"    def run(self):\n"
        b"        def local_step():\n"
        b"            return 1\n"
        b"        return local_step()\n"
    )
    py_parsed = TreeSitterCodeParser().parse_file("src/nested.py", py_source, FIXED_TIMESTAMP)
    py_map = {sym.qualified_name: sym for sym in py_parsed.symbols}
    assert py_map["outer"].kind == SymbolKind.FUNCTION
    assert py_map["outer.inner"].kind == SymbolKind.FUNCTION
    assert "outer.INNER_LOCAL" not in py_map
    assert py_map["Service.run"].kind == SymbolKind.METHOD
    assert py_map["Service.run.local_step"].kind == SymbolKind.FUNCTION

    ts_source = (
        b"export function buildHandler(prefix: string) {\n"
        b"  function format(name: string): string { return prefix + name; }\n"
        b"  return format;\n"
        b"}\n"
    )
    ts_parsed = TreeSitterCodeParser().parse_file("web/nest.ts", ts_source, FIXED_TIMESTAMP)
    ts_map = {sym.qualified_name: sym for sym in ts_parsed.symbols}
    assert ts_map["buildHandler"].kind == SymbolKind.FUNCTION
    assert ts_map["buildHandler.format"].kind == SymbolKind.FUNCTION


def test_rust_impl_blocks_emit_no_duplicate_class_and_extract_constants() -> None:
    """Suppress bogus Rust impl CLASS duplicates while retaining methods, traits, and consts."""
    source = (
        b"pub const MAX_SIZE: usize = 64;\n"
        b"pub trait Sizable { fn size(&self) -> usize; }\n"
        b"pub struct Cache { len: usize }\n"
        b"impl Cache {\n    pub fn len(&self) -> usize { self.len }\n}\n"
        b"impl Sizable for Cache {\n    fn size(&self) -> usize { self.len }\n}\n"
    )
    parsed = TreeSitterCodeParser().parse_file("src/cache.rs", source, FIXED_TIMESTAMP)
    by_id = {sym.symbol_id: sym for sym in parsed.symbols}
    assert by_id["src/cache.rs::MAX_SIZE"].kind == SymbolKind.CONSTANT
    assert by_id["src/cache.rs::Cache"].kind == SymbolKind.STRUCT
    assert "src/cache.rs::Cache#2" not in by_id
    assert "src/cache.rs::Cache#3" not in by_id
    assert by_id["src/cache.rs::Cache.len"].kind == SymbolKind.METHOD
    assert by_id["src/cache.rs::Cache.size"].kind == SymbolKind.METHOD
    assert ("Cache", "Sizable", EdgeKind.IMPLEMENTS) in {
        (edge.source_symbol, edge.target_name, edge.kind) for edge in parsed.edges
    }


def test_es_class_field_arrows_and_binding_signatures_and_aliases() -> None:
    """Extract JS/TS class-field arrows, binding-aware signatures, constants, and re-exports."""
    ts_source = (
        b'export { UserRole as Role } from "./types";\n'
        b"export const API_TIMEOUT = 5000;\n"
        b"const computeScore = (x: number): number => { return x * 2; };\n"
        b"export class Controller {\n"
        b"  handle = (req: string): string => { return req.trim(); };\n"
        b"}\n"
    )
    ts_parsed = TreeSitterCodeParser().parse_file("web/ctrl.ts", ts_source, FIXED_TIMESTAMP)
    ts_map = {sym.qualified_name: sym for sym in ts_parsed.symbols}
    assert ts_map["API_TIMEOUT"].kind == SymbolKind.CONSTANT
    assert ts_map["computeScore"].kind == SymbolKind.FUNCTION
    assert ts_map["computeScore"].signature.startswith("computeScore = (x: number): number =>")
    assert ts_map["Controller.handle"].kind == SymbolKind.METHOD
    assert ts_map["Controller.handle"].signature.startswith("handle = (req: string): string =>")
    export_targets = {edge.target_name for edge in ts_parsed.edges if edge.kind == EdgeKind.EXPORTS}
    assert "Role" in export_targets
    assert "UserRole" not in export_targets

    js_source = b"class Widget {\n  onClick = (ev) => { return ev; };\n}\n"
    js_parsed = TreeSitterCodeParser().parse_file("web/widget.js", js_source, FIXED_TIMESTAMP)
    js_map = {sym.qualified_name: sym for sym in js_parsed.symbols}
    assert js_map["Widget.onClick"].kind == SymbolKind.METHOD


def test_python_uppercase_constants_and_java_package_noise_exclusion() -> None:
    """Extract top-level Python constants except __all__ and ignore Java package as import."""
    py_source = (
        b'__all__ = ["PublicApi"]\n'
        b"MAX_RETRIES = 3\n"
        b"lower_cache = {}\n"
        b"def run_job():\n    return MAX_RETRIES\n"
    )
    py_parsed = TreeSitterCodeParser().parse_file("jobs/worker.py", py_source, FIXED_TIMESTAMP)
    py_map = {sym.qualified_name: sym for sym in py_parsed.symbols}
    assert py_map["MAX_RETRIES"].kind == SymbolKind.CONSTANT
    assert "__all__" not in py_map
    assert "lower_cache" not in py_map

    java_source = b"package com.acme.billing;\nimport java.util.List;\nclass Invoice {}\n"
    java_parsed = TreeSitterCodeParser().parse_file(
        "src/Invoice.java", java_source, FIXED_TIMESTAMP
    )
    import_targets = {
        edge.target_name for edge in java_parsed.edges if edge.kind == EdgeKind.IMPORTS
    }
    assert "java.util.List" in import_targets
    assert "com.acme.billing" not in import_targets


def test_structured_markup_and_query_files_use_accurate_symbol_kinds() -> None:
    """Classify Markdown headings, CSS rules, SQL tables, and TOML/YAML/JSON keys accurately."""
    parser = TreeSitterCodeParser()
    md_parsed = parser.parse_file("README.md", b"# CodePack\n## Design\n", FIXED_TIMESTAMP)
    assert [s.kind for s in md_parsed.symbols] == [SymbolKind.HEADING, SymbolKind.HEADING]

    css_parsed = parser.parse_file("styles.css", b".btn { color: red; }\n", FIXED_TIMESTAMP)
    assert css_parsed.symbols[0].kind == SymbolKind.RULE

    sql_parsed = parser.parse_file("schema.sql", b"CREATE TABLE users (id INT);\n", FIXED_TIMESTAMP)
    assert sql_parsed.symbols[0].kind == SymbolKind.SECTION

    toml_parsed = parser.parse_file("cfg.toml", b'[db]\nhost = "localhost"\n', FIXED_TIMESTAMP)
    assert [(s.qualified_name, s.kind) for s in toml_parsed.symbols] == [
        ("db", SymbolKind.SECTION),
        ("db.host", SymbolKind.KEY),
    ]


def test_long_doc_comment_lookback_and_multiline_literal_hash_sensitivity() -> None:
    """Preserve 30+ line doc comments and keep multiline string trailing space sensitivity."""
    doc_lines = [f"// Line {idx} of detailed contract documentation." for idx in range(1, 32)]
    ts_source = ("\n".join(doc_lines) + "\nexport function ping(): number { return 1; }\n").encode()
    parsed = TreeSitterCodeParser().parse_file("src/ping.ts", ts_source, FIXED_TIMESTAMP)
    assert parsed.symbols[0].docstring.count("\n") == 30
    assert "Line 1 of detailed" in parsed.symbols[0].docstring
    assert "Line 31 of detailed" in parsed.symbols[0].docstring

    code_base = "def f():\n    x = 1"
    code_trailing = "def f():   \n    x = 1   "
    assert compute_symbol_hash("f", "def f():", code_base) == compute_symbol_hash(
        "f", "def f():", code_trailing
    )

    lit_a = 'def f():\n    s = """\nhello\n"""'
    lit_b = 'def f():\n    s = """\nhello   \n"""'
    assert compute_symbol_hash("f", "def f():", lit_a) != compute_symbol_hash(
        "f", "def f():", lit_b
    )


@pytest.mark.parametrize(
    ("file_path", "head_text", "expected_language"),
    [
        ("math/solver.m", "function y = add(a, b)\n  y = a + b;\nend\n", "matlab"),
        ("ios/App.m", "#import <Foundation/Foundation.h>\n@interface App : NSObject\n", "objc"),
        ("rtl/mux.v", '`include "defs.vh"\nmodule mux(input logic a);\nendmodule\n', "verilog"),
        ("cmd/main.v", "module main\nimport os\nfn add(a int) int { return a }\n", "v"),
        ("inc/pt.h", "struct Point { int x; };\n", "c"),
        ("inc/eng.h", "namespace engine {\nclass Engine {};\n}\n", "cpp"),
        ("inc/vw.h", "@interface View : NSObject\n@end\n", "objc"),
        ("DOCKERFILE", "FROM python:3.14\n", "dockerfile"),
        ("JENKINSFILE", "pipeline {}\n", "groovy"),
        ("CMAKELISTS.TXT", "project(app)\n", "cmake"),
        ("gemfile", "source 'https://rubygems.org'\n", "ruby"),
    ],
)
def test_ambiguous_extensions_and_case_insensitive_filenames_resolve_accurately(
    file_path: str, head_text: str, expected_language: str
) -> None:
    """Disambiguate .m/.v/.h headers cleanly and detect special filenames case-insensitively."""
    assert detect_language(file_path, head_text=head_text) == expected_language


def test_mlx_zip_archive_is_rejected_cleanly() -> None:
    """Reject ZIP-packaged MATLAB live script (.mlx) payloads with ParsingError."""
    zip_payload = b"PK\x03\x04\x14\x00\x00\x00\x08\x00live_script"
    with pytest.raises(ParsingError, match="binary"):
        TreeSitterCodeParser().parse_file("notebooks/demo.mlx", zip_payload, FIXED_TIMESTAMP)
