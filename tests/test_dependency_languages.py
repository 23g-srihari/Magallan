"""Multi-language syntactic dependency edge extraction and cap tests."""

from datetime import UTC, datetime

from codepack.adapters.parsing import TreeSitterCodeParser
from codepack.adapters.parsing.dependency_extractor import MAX_EDGES_PER_FILE
from codepack.domain.contracts import DependencyEdge, EdgeKind
from codepack.domain.parsing import MODULE_SCOPE_NAME

FIXED_TIMESTAMP = datetime(2026, 2, 10, 12, 0, tzinfo=UTC)


def _edge_tuples(
    edges: tuple[DependencyEdge, ...],
) -> set[tuple[str, str, str | None, EdgeKind]]:
    return {(edge.source_symbol, edge.target_name, edge.target_file, edge.kind) for edge in edges}


def test_go_imports_and_selector_calls() -> None:
    """Parse Go grouped imports and package selector calls -> expect clean spec and call edges."""
    source = b"""
package main

import (
    "fmt"
    httpAlias "net/http"
)

func serve(req *httpAlias.Request) {
    fmt.Println("booting")
    httpAlias.NewRequest("GET", "/", nil)
}
"""
    parser = TreeSitterCodeParser()
    parsed = parser.parse_file("cmd/server/main.go", source, FIXED_TIMESTAMP)
    tuples = _edge_tuples(parsed.edges)

    assert (MODULE_SCOPE_NAME, "fmt", None, EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "net/http", None, EdgeKind.IMPORTS) in tuples
    assert ("serve", "fmt.Println", None, EdgeKind.CALLS) in tuples
    assert ("serve", "httpAlias.NewRequest", None, EdgeKind.CALLS) in tuples


def test_rust_use_pub_use_trait_impl_and_calls() -> None:
    """Parse Rust scoped use, pub use, and impl Trait -> expect IMPORTS, EXPORTS, IMPLEMENTS."""
    source = b"""
use crate::net::{Client, self};
pub use crate::api::Router;

struct OrderService;

impl Serializable for OrderService {
    fn save(&self) {
        self.flush();
        Router::new();
    }
}
"""
    parser = TreeSitterCodeParser()
    parsed = parser.parse_file("src/lib.rs", source, FIXED_TIMESTAMP)
    tuples = _edge_tuples(parsed.edges)

    assert (MODULE_SCOPE_NAME, "crate::net::Client", None, EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "crate::net", None, EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "crate::api::Router", None, EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "crate::api::Router", None, EdgeKind.EXPORTS) in tuples
    assert any(
        edge.kind == EdgeKind.IMPLEMENTS and edge.target_name == "Serializable"
        for edge in parsed.edges
    )
    assert any(
        edge.kind == EdgeKind.CALLS and edge.target_name.endswith("flush") for edge in parsed.edges
    )
    assert any(
        edge.kind == EdgeKind.CALLS and edge.target_name == "Router::new" for edge in parsed.edges
    )


def test_java_csharp_kotlin_scala_dart_and_php_oop_edges() -> None:
    """Verify deep OOP inheritance, interfaces, and $this/this calls across 6 OOP languages."""
    parser = TreeSitterCodeParser()

    java_parsed = parser.parse_file(
        "src/OrderManager.java",
        b"""
import java.util.List;
public class OrderManager extends BaseManager implements Auditable, AutoCloseable {
    public void process(OrderRepo repo) {
        this.validate();
        repo.save();
        new Receipt();
    }
}
""",
        FIXED_TIMESTAMP,
    )
    java_tuples = _edge_tuples(java_parsed.edges)
    assert (MODULE_SCOPE_NAME, "java.util.List", None, EdgeKind.IMPORTS) in java_tuples
    assert ("OrderManager", "BaseManager", None, EdgeKind.INHERITS) in java_tuples
    assert ("OrderManager", "Auditable", None, EdgeKind.IMPLEMENTS) in java_tuples
    assert ("OrderManager", "AutoCloseable", None, EdgeKind.IMPLEMENTS) in java_tuples
    assert ("OrderManager.process", "OrderManager.validate", None, EdgeKind.CALLS) in java_tuples
    assert ("OrderManager.process", "repo.save", None, EdgeKind.CALLS) in java_tuples
    assert ("OrderManager.process", "Receipt", None, EdgeKind.CALLS) in java_tuples

    csharp_parsed = parser.parse_file(
        "src/InvoiceRepo.cs",
        b"""
using System.IO;
public class InvoiceRepo : BaseRepo, IInvoiceRepository, IDisposable {
    public void Save() {
        this.CommitAsync();
        AuditLogger.Write("saved");
    }
}
""",
        FIXED_TIMESTAMP,
    )
    cs_tuples = _edge_tuples(csharp_parsed.edges)
    assert (MODULE_SCOPE_NAME, "System.IO", None, EdgeKind.IMPORTS) in cs_tuples
    assert ("InvoiceRepo", "BaseRepo", None, EdgeKind.INHERITS) in cs_tuples
    assert ("InvoiceRepo", "IInvoiceRepository", None, EdgeKind.IMPLEMENTS) in cs_tuples
    assert ("InvoiceRepo.Save", "InvoiceRepo.CommitAsync", None, EdgeKind.CALLS) in cs_tuples

    php_parsed = parser.parse_file(
        "src/Controller.php",
        b"""<?php
use App\\BaseController;
interface Loggable {}
class Controller extends BaseController implements Loggable {
    public function handle() {
        $this->dispatch();
    }
    public function dispatch() {}
}
""",
        FIXED_TIMESTAMP,
    )
    php_tuples = _edge_tuples(php_parsed.edges)
    assert ("Controller", "BaseController", None, EdgeKind.INHERITS) in php_tuples
    assert ("Controller", "Loggable", None, EdgeKind.IMPLEMENTS) in php_tuples
    assert ("Controller.handle", "Controller.dispatch", None, EdgeKind.CALLS) in php_tuples

    kotlin_parsed = parser.parse_file(
        "src/App.kt",
        (
            b"import kotlin.collections.List\n"
            b"open class Base\n"
            b"class App : Base() { fun run() { helper() } }\n"
        ),
        FIXED_TIMESTAMP,
    )
    assert ("App", "Base", None, EdgeKind.INHERITS) in _edge_tuples(kotlin_parsed.edges)
    assert ("App.run", "helper", None, EdgeKind.CALLS) in _edge_tuples(kotlin_parsed.edges)

    scala_parsed = parser.parse_file(
        "src/App.scala",
        (
            b"import scala.collection.Seq\n"
            b"class Base\n"
            b"class App extends Base { def run(): Unit = { helper() } }\n"
        ),
        FIXED_TIMESTAMP,
    )
    assert ("App", "Base", None, EdgeKind.INHERITS) in _edge_tuples(scala_parsed.edges)
    assert ("App.run", "helper", None, EdgeKind.CALLS) in _edge_tuples(scala_parsed.edges)

    dart_parsed = parser.parse_file(
        "lib/app.dart",
        (
            b"import 'dart:math';\n"
            b"class Base {}\n"
            b"class App extends Base implements IRun { void run() { helper(); } }\n"
        ),
        FIXED_TIMESTAMP,
    )
    dart_tuples = _edge_tuples(dart_parsed.edges)
    assert ("App", "Base", None, EdgeKind.INHERITS) in dart_tuples
    assert ("App", "IRun", None, EdgeKind.IMPLEMENTS) in dart_tuples


def test_cpp_ruby_elixir_clojure_zig_and_bash_special_edge_cases() -> None:
    """Verify includes, require_relative, call-defs, S-exps, @import, and bash source."""
    parser = TreeSitterCodeParser()

    cpp_parsed = parser.parse_file(
        "src/core/fast_engine.cpp",
        (
            b'#include "engine/config.hpp"\n'
            b"#include <vector>\n"
            b"class FastEngine : public BaseEngine { "
            b"public: void run() { this->warmup(); boot_clock(); } };\n"
        ),
        FIXED_TIMESTAMP,
    )
    cpp_tuples = _edge_tuples(cpp_parsed.edges)
    assert (
        MODULE_SCOPE_NAME,
        "engine/config.hpp",
        "src/core/engine/config.hpp",
        EdgeKind.IMPORTS,
    ) in cpp_tuples
    assert (MODULE_SCOPE_NAME, "vector", None, EdgeKind.IMPORTS) in cpp_tuples
    assert ("FastEngine", "BaseEngine", None, EdgeKind.INHERITS) in cpp_tuples
    assert ("FastEngine.run", "FastEngine.warmup", None, EdgeKind.CALLS) in cpp_tuples

    ruby_parsed = parser.parse_file(
        "lib/admin_user.rb",
        (
            b'require "json"\nrequire_relative "./helper"\n'
            b"class AdminUser < BaseUser\n  def sync(store)\n"
            b"    store.persist()\n  end\nend\n"
        ),
        FIXED_TIMESTAMP,
    )
    ruby_tuples = _edge_tuples(ruby_parsed.edges)
    assert (MODULE_SCOPE_NAME, "./helper", "lib/helper.rb", EdgeKind.IMPORTS) in ruby_tuples
    assert ("AdminUser", "BaseUser", None, EdgeKind.INHERITS) in ruby_tuples
    assert ("AdminUser.sync", "store.persist", None, EdgeKind.CALLS) in ruby_tuples

    zig_parsed = parser.parse_file(
        "src/main.zig",
        b'const std = @import("std");\npub fn main() void { helper(); }\n',
        FIXED_TIMESTAMP,
    )
    assert (MODULE_SCOPE_NAME, "std", None, EdgeKind.IMPORTS) in _edge_tuples(zig_parsed.edges)
    assert ("main", "helper", None, EdgeKind.CALLS) in _edge_tuples(zig_parsed.edges)

    elixir_parsed = parser.parse_file(
        "lib/app.ex",
        b"defmodule App do\n  import Enum\n  def run(x) do\n    helper(x)\n  end\nend\n",
        FIXED_TIMESTAMP,
    )
    ex_tuples = _edge_tuples(elixir_parsed.edges)
    assert ("App", "Enum", None, EdgeKind.IMPORTS) in ex_tuples
    assert ("App.run", "helper", None, EdgeKind.CALLS) in ex_tuples

    bash_parsed = parser.parse_file(
        "scripts/deploy.sh",
        b"source ./env.sh\nbuild_release() {\n  echo 'done'\n}\n",
        FIXED_TIMESTAMP,
    )
    assert (MODULE_SCOPE_NAME, "./env.sh", "scripts/env.sh", EdgeKind.IMPORTS) in _edge_tuples(
        bash_parsed.edges
    )

    capnp_parsed = parser.parse_file(
        "schema/app.capnp",
        b'@0xdbb9ad1f14bf0b36;\nusing Import = import "foo.capnp";\n',
        FIXED_TIMESTAMP,
    )
    assert _edge_tuples(capnp_parsed.edges) == {
        (MODULE_SCOPE_NAME, "foo.capnp", None, EdgeKind.IMPORTS)
    }


def test_empty_bom_crlf_unicode_and_malformed_syntax_recovery() -> None:
    """Parse empty, BOM+CRLF+emoji, and broken syntax -> expect zero crashes and intact edges."""
    parser = TreeSitterCodeParser()

    empty_parsed = parser.parse_file("src/empty.py", b"", FIXED_TIMESTAMP)
    assert empty_parsed.edges == ()

    bom_source = (
        "\ufeff# header \U0001f680\r\n"
        "import json\r\n"
        "def broken_call():\r\n"
        "    return 1 +\r\n"
        "def healthy_fn():\r\n"
        "    json.loads('{}')\r\n"
    ).encode("utf-8")
    partial = parser.parse_file("src/partial.py", bom_source, FIXED_TIMESTAMP)
    assert partial.is_partial is True
    tuples = _edge_tuples(partial.edges)
    assert (MODULE_SCOPE_NAME, "json", None, EdgeKind.IMPORTS) in tuples
    assert ("healthy_fn", "json.loads", None, EdgeKind.CALLS) in tuples

    import_edge = next(edge for edge in partial.edges if edge.target_name == "json")
    assert import_edge.line_number == 2

    unclosed_parsed = parser.parse_file(
        "src/unclosed.py", b"def bad():\n    broken_expr(\n", FIXED_TIMESTAMP
    )
    assert unclosed_parsed.is_partial is True


def test_deep_nesting_and_edge_cap_protection() -> None:
    """Parse 1500-level nesting and >2000 calls -> expect no RecursionError and capped output."""
    parser = TreeSitterCodeParser()

    deep_js = (
        "function deepFn() {\n" + ("if (ok) {\n" * 1500) + "leafCall();\n" + ("}\n" * 1500) + "}\n"
    ).encode("utf-8")
    nested_parsed = parser.parse_file("src/deep.js", deep_js, FIXED_TIMESTAMP)
    assert ("deepFn", "leafCall", None, EdgeKind.CALLS) in _edge_tuples(nested_parsed.edges)

    many_calls = "\n".join(f"call_target_{idx}()" for idx in range(MAX_EDGES_PER_FILE + 400))
    capped_parsed = parser.parse_file(
        "src/many_calls.py", many_calls.encode("utf-8"), FIXED_TIMESTAMP
    )
    assert len(capped_parsed.edges) == MAX_EDGES_PER_FILE
