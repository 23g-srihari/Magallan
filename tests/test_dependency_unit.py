"""Exhaustive deep edge-case tests for syntactic dependency edge extraction."""

from datetime import UTC, datetime

import pytest

from codepack.adapters.parsing import TreeSitterCodeParser
from codepack.domain.contracts import DependencyEdge, EdgeKind
from codepack.domain.parsing import (
    MODULE_SCOPE_NAME,
    deduplicate_edges,
    normalize_callee_target,
    resolve_relative_target_file,
    strip_wrapping_quotes,
)

FIXED_TIMESTAMP = datetime(2026, 2, 10, 12, 0, tzinfo=UTC)


def _edge_tuples(
    edges: tuple[DependencyEdge, ...],
) -> set[tuple[str, str, str | None, EdgeKind]]:
    return {(edge.source_symbol, edge.target_name, edge.target_file, edge.kind) for edge in edges}


def test_strip_wrapping_quotes_handles_quotes_brackets_and_short_strings() -> None:
    """Strip quotes and angle brackets cleanly -> expect intact mismatched or short text."""
    assert strip_wrapping_quotes('  "./auth"  ') == "./auth"
    assert strip_wrapping_quotes("'../db'") == "../db"
    assert strip_wrapping_quotes("`mod/sub`") == "mod/sub"
    assert strip_wrapping_quotes("<vector>") == "vector"
    assert strip_wrapping_quotes('"') == '"'
    assert strip_wrapping_quotes("") == ""
    assert strip_wrapping_quotes('"unclosed') == '"unclosed'


@pytest.mark.parametrize(
    ("raw_callee", "class_scope", "expected_target"),
    [
        ("self.save", "UserService", "UserService.save"),
        ("this.render", "Widget", "Widget.render"),
        ("cls.from_json", "Order", "Order.from_json"),
        ("this->dispatch", "Router", "Router.dispatch"),
        ("$this->go", "Controller", "Controller.go"),
        ("$this.Helper", "TaskRunner", "TaskRunner.Helper"),
        ("self.ping", "", "ping"),
        ("self.", "UserService", ""),
        ("  api.fetch  ", "UserService", "api.fetch"),
        ("bad\ncall", "UserService", ""),
        ("fn(a, b)", "UserService", ""),
        ("x = y", "UserService", ""),
        ("a" * 120, "", "a" * 120),
        ("a" * 121, "", ""),
    ],
)
def test_normalize_callee_target_resolves_receivers_and_filters_noise(
    raw_callee: str,
    class_scope: str,
    expected_target: str,
) -> None:
    """Normalize callee strings and self/this receivers -> expect exact cleaned name or empty."""
    assert normalize_callee_target(raw_callee, class_scope=class_scope) == expected_target


@pytest.mark.parametrize(
    ("source_file", "import_spec", "default_ext", "quoted_include", "expected_path"),
    [
        ("src/app/views.py", ".helpers", ".py", False, "src/app/helpers.py"),
        ("src/app/views.py", "..core.db", ".py", False, "src/core/db.py"),
        ("src/app/views.py", "....escape", ".py", False, None),
        ("src/app/views.py", ".", ".py", False, None),
        ("src/web/app.ts", "./auth", "", False, "src/web/auth"),
        ("src/web/app.ts", "./", "", False, None),
        ("src/web/app.ts", "../shared/client", "", False, "src/shared/client"),
        ("src/web/app.ts", r"..\shared\win", "", False, "src/shared/win"),
        ("src/web/app.ts", "../../../../etc/passwd", "", False, None),
        ("lib/worker.rb", "./helper", ".rb", False, "lib/helper.rb"),
        ("lib/worker.rb", "./native.so", ".rb", False, "lib/native.so"),
        ("src/engine/main.cpp", "config.hpp", "", True, "src/engine/config.hpp"),
        ("src/engine/main.cpp", "vector", "", False, None),
        ("src/engine/main.cpp", "../outside/x.h", "", True, "src/outside/x.h"),
        ("src/engine/main.cpp", "../../../../etc/passwd", "", True, None),
        ("../outside.py", "./local", ".py", False, None),
        ("src/app.py", "   ", ".py", False, None),
        ("src/app/views.py", ".helpers", "", False, "src/app/helpers"),
    ],
)
def test_resolve_relative_target_file_resolves_safe_paths_and_blocks_escapes(
    source_file: str,
    import_spec: str,
    default_ext: str,
    quoted_include: bool,
    expected_path: str | None,
) -> None:
    """Resolve relative imports declaratively -> expect safe repo path or None on escape."""
    assert (
        resolve_relative_target_file(
            source_file,
            import_spec,
            is_quoted=quoted_include,
            default_extension=default_ext,
            supports_quoted_local_include=quoted_include,
        )
        == expected_path
    )


def test_deduplicate_edges_keeps_earliest_line_and_distinct_kinds() -> None:
    """Deduplicate duplicate edges by identity -> expect earliest line kept and kinds separate."""
    first = DependencyEdge(
        source_file="src/a.rs",
        source_symbol=MODULE_SCOPE_NAME,
        target_name="crate::api",
        kind=EdgeKind.IMPORTS,
        line_number=2,
    )
    duplicate_later = DependencyEdge(
        source_file="src/a.rs",
        source_symbol=MODULE_SCOPE_NAME,
        target_name="crate::api",
        kind=EdgeKind.IMPORTS,
        line_number=19,
    )
    distinct_kind = DependencyEdge(
        source_file="src/a.rs",
        source_symbol=MODULE_SCOPE_NAME,
        target_name="crate::api",
        kind=EdgeKind.EXPORTS,
        line_number=2,
    )
    result = deduplicate_edges([first, duplicate_later, distinct_kind])
    assert result == (first, distinct_kind)
    assert result[0].line_number == 2


def test_python_imports_all_exports_and_relative_file_resolution() -> None:
    """Parse Python imports, relative imports, and __all__ -> expect IMPORTS and EXPORTS edges."""
    source = b"""
import os, sys as system_mod
import pkg.sub.util
from collections.abc import Sequence, Mapping as MapType
from .helpers import sanitize
from ..shared import audit
from . import constants
from .legacy import *

__all__ = ["PublicService", "sanitize"]

def local_only() -> None:
    __all__ = ["IgnoredLocal"]
"""
    parser = TreeSitterCodeParser()
    parsed = parser.parse_file("src/billing/service.py", source, FIXED_TIMESTAMP)
    tuples = _edge_tuples(parsed.edges)

    assert (MODULE_SCOPE_NAME, "os", None, EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "sys", None, EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "pkg.sub.util", None, EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "collections.abc.Sequence", None, EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "collections.abc.Mapping", None, EdgeKind.IMPORTS) in tuples
    assert (
        MODULE_SCOPE_NAME,
        ".helpers.sanitize",
        "src/billing/helpers.py",
        EdgeKind.IMPORTS,
    ) in tuples
    assert (MODULE_SCOPE_NAME, "..shared.audit", "src/shared.py", EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, ".constants", "src/billing/constants.py", EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, ".legacy.*", "src/billing/legacy.py", EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "PublicService", None, EdgeKind.EXPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "sanitize", None, EdgeKind.EXPORTS) in tuples
    assert all(edge.target_name != "IgnoredLocal" for edge in parsed.edges)


def test_python_inheritance_decorators_self_cls_and_chained_calls() -> None:
    """Parse Python classes, decorators, self/cls, and chains -> expect exact scopes and filters."""
    source = b"""
def trace(label: str):
    return lambda fn: fn

@trace("outer")
class OrderService(BaseService, mixins.AuditMixin, Generic[Order], metaclass=MetaOrder):
    @trace("method")
    def submit(self, db):
        self.validate()
        self.validate()
        self.__class_helper = build_helper(lambda item_row: item_row)
        Registry[Order](self)
        return db.query(Order).filter_by(active=True).first()

    @classmethod
    def create_default(cls):
        return cls.build_empty()
"""
    parser = TreeSitterCodeParser()
    parsed = parser.parse_file("src/orders.py", source, FIXED_TIMESTAMP)
    tuples = _edge_tuples(parsed.edges)

    assert ("OrderService", "BaseService", None, EdgeKind.INHERITS) in tuples
    assert ("OrderService", "mixins.AuditMixin", None, EdgeKind.INHERITS) in tuples
    assert ("OrderService", "Generic", None, EdgeKind.INHERITS) in tuples
    assert all(edge.target_name != "MetaOrder" for edge in parsed.edges)

    assert (MODULE_SCOPE_NAME, "trace", None, EdgeKind.CALLS) in tuples
    assert ("OrderService", "trace", None, EdgeKind.CALLS) in tuples
    assert ("OrderService.submit", "trace", None, EdgeKind.CALLS) not in tuples

    assert ("OrderService.submit", "OrderService.validate", None, EdgeKind.CALLS) in tuples
    assert ("OrderService.submit", "build_helper", None, EdgeKind.CALLS) in tuples
    assert ("OrderService.submit", "Registry", None, EdgeKind.CALLS) in tuples
    assert ("OrderService.submit", "first", None, EdgeKind.CALLS) in tuples
    assert ("OrderService.submit", "filter_by", None, EdgeKind.CALLS) in tuples
    assert ("OrderService.submit", "db.query", None, EdgeKind.CALLS) in tuples
    assert (
        "OrderService.create_default",
        "OrderService.build_empty",
        None,
        EdgeKind.CALLS,
    ) in tuples

    validate_edges = [
        edge
        for edge in parsed.edges
        if edge.source_symbol == "OrderService.submit"
        and edge.target_name == "OrderService.validate"
    ]
    assert len(validate_edges) == 1


def test_javascript_and_typescript_imports_exports_require_and_heritage() -> None:
    """Parse TS imports, re-exports, require(), and heritage -> expect all 5 edge kinds."""
    source = b"""
import React from "react";
import { verifyJwt } from "./auth/jwt";
export { TokenPayload, UserRole as Role } from "./types";
export * from "./helpers";

const legacyDb = require("../legacy/db");

export class AuthController extends BaseController<User> implements Cacheable, AuditAware {
    login(req: Request) {
        this.checkRateLimit();
        const err = new AuthError("denied");
        (() => doInnerWork())();
        return legacyDb.lookup(req).then((ok) => ok);
    }
}

export const AUTH_VERSION = "2.0";
"""
    parser = TreeSitterCodeParser()
    parsed = parser.parse_file("src/web/auth_controller.ts", source, FIXED_TIMESTAMP)
    tuples = _edge_tuples(parsed.edges)

    assert (MODULE_SCOPE_NAME, "react", None, EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "./auth/jwt", "src/web/auth/jwt", EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "./types", "src/web/types", EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "TokenPayload", "src/web/types", EdgeKind.EXPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "Role", "src/web/types", EdgeKind.EXPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "./helpers", "src/web/helpers", EdgeKind.IMPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "./helpers.*", "src/web/helpers", EdgeKind.EXPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "../legacy/db", "src/legacy/db", EdgeKind.IMPORTS) in tuples
    assert all(
        not (edge.kind == EdgeKind.CALLS and edge.target_name == "require") for edge in parsed.edges
    )

    assert (MODULE_SCOPE_NAME, "AuthController", None, EdgeKind.EXPORTS) in tuples
    assert (MODULE_SCOPE_NAME, "AUTH_VERSION", None, EdgeKind.EXPORTS) in tuples
    assert ("AuthController", "BaseController", None, EdgeKind.INHERITS) in tuples
    assert ("AuthController", "Cacheable", None, EdgeKind.IMPLEMENTS) in tuples
    assert ("AuthController", "AuditAware", None, EdgeKind.IMPLEMENTS) in tuples
    assert ("AuthController.login", "AuthController.checkRateLimit", None, EdgeKind.CALLS) in tuples
    assert ("AuthController.login", "AuthError", None, EdgeKind.CALLS) in tuples
    assert ("AuthController.login", "doInnerWork", None, EdgeKind.CALLS) in tuples
    assert ("AuthController.login", "then", None, EdgeKind.CALLS) in tuples
    assert ("AuthController.login", "legacyDb.lookup", None, EdgeKind.CALLS) in tuples
    assert all("=>" not in edge.target_name for edge in parsed.edges)
