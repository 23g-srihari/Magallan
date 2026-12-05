"""Exhaustive edge-case tests for Step 3.3 exact '...' skeletonizer and malformed-code shields."""

from datetime import UTC, datetime

import pytest

from codepack import ConfigurationError, load_settings
from codepack.adapters.parsing import TreeSitterCodeParser
from codepack.adapters.tokens import TiktokenCounter
from codepack.domain.contracts import SymbolKind
from codepack.domain.parsing import (
    BodyCollapseSpan,
    merge_collapse_spans,
    render_collapsed_skeleton,
)

FIXED_TIMESTAMP = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


def _large_python_service_bytes() -> bytes:
    lines = [
        "from dataclasses import dataclass",
        "from decimal import Decimal",
        "",
        "TAX_RATE = Decimal('0.18')",
        "",
        "@dataclass(frozen=True)",
        "class InvoiceCalculator:",
        '    """Compute itemized totals and audit ledger rows."""',
        "",
        "    currency: str",
    ]
    for idx in range(1, 12):
        lines.extend(
            [
                "",
                f"    def compute_tier_{idx}(self, base_amount: Decimal, qty: int) -> Decimal:",
                f'        """Calculate tier {idx} discounted subtotal."""',
                "        if qty <= 0:",
                "            raise ValueError('Quantity must be strictly positive.')",
                "        if base_amount < Decimal('0.00'):",
                "            raise ValueError('Base amount cannot be negative.')",
                "        subtotal = base_amount * Decimal(qty)",
                f"        discount = subtotal * Decimal('0.0{idx % 9 + 1}')",
                "        taxable_base = max(Decimal('0.00'), subtotal - discount)",
                "        tax_due = taxable_base * TAX_RATE",
                "        adjusted = taxable_base + tax_due",
                "        return adjusted.quantize(Decimal('0.01'))",
            ]
        )
    lines.extend(
        [
            "",
            "def finalize_receipt(reference_code: str, net_total: Decimal) -> str:",
            "    normalized_code = reference_code.strip().upper()",
            "    if not normalized_code:",
            "        raise ValueError('Reference code is required.')",
            "    formatted_total = f'{net_total:.2f}'",
            "    return f'{normalized_code}:{formatted_total}'",
            "",
        ]
    )
    return "\n".join(lines).encode("utf-8")


def test_skeleton_max_tokens_settings_defaults_and_bounds() -> None:
    """Validate skeleton_max_tokens default and min boundary -> expect 1500 and error < 128."""
    defaults = load_settings()
    assert defaults.skeleton_max_tokens == 1500
    assert load_settings({"skeleton_max_tokens": 128}).skeleton_max_tokens == 128
    with pytest.raises(ConfigurationError):
        load_settings({"skeleton_max_tokens": 127})
    with pytest.raises(ConfigurationError):
        load_settings({"skeleton_max_tokens": True})


def test_python_skeleton_achieves_high_token_reduction_and_preserves_headers() -> None:
    """Collapse multi-method Python service -> expect >=75% token drop and intact signatures."""
    source_bytes = _large_python_service_bytes()
    tiktoken_counter = TiktokenCounter()
    parser = TreeSitterCodeParser(token_counter=tiktoken_counter)
    parsed = parser.parse_file("billing/invoice.py", source_bytes, FIXED_TIMESTAMP)
    skeleton = parsed.file_skeleton

    raw_tokens = tiktoken_counter.count_tokens(source_bytes.decode("utf-8"))
    reduction_ratio = 1.0 - (skeleton.token_count / raw_tokens)

    assert reduction_ratio >= 0.75
    assert "from dataclasses import dataclass" in skeleton.skeleton_text
    assert "class InvoiceCalculator:" in skeleton.skeleton_text
    assert "    def compute_tier_1(self, base_amount: Decimal, qty: int) -> Decimal: ..." in (
        skeleton.skeleton_text
    )
    assert "def finalize_receipt(reference_code: str, net_total: Decimal) -> str: ..." in (
        skeleton.skeleton_text
    )
    assert "discount = subtotal" not in skeleton.skeleton_text
    assert len(parsed.symbols) == 14
    assert parsed.symbols[0].name == "TAX_RATE"
    assert parsed.symbols[0].kind == SymbolKind.CONSTANT
    assert any("adjusted.quantize" in sym.body for sym in parsed.symbols)


@pytest.mark.parametrize(
    ("file_path", "source_bytes", "expected_snippets", "hidden_snippets"),
    [
        (
            "src/auth.ts",
            (
                b"import type { Session } from './types';\n"
                b"export interface AuthResult {\n"
                b"  ok: boolean;\n"
                b"  verifySignature(raw: string): boolean;\n"
                b"}\n"
                b"export class TokenService {\n"
                b"  async verify(token: string): Promise<boolean> {\n"
                b"    const normalized = token.trim();\n"
                b"    return normalized.length > 10;\n"
                b"  }\n"
                b"}\n"
            ),
            [
                "verifySignature(raw: string): boolean;",
                "async verify(token: string): Promise<boolean> { ... }",
            ],
            ["const normalized = token.trim();"],
        ),
        (
            "pkg/cache.go",
            (
                b'package cache\nimport "strings"\n'
                b"type Store struct { prefix string }\n"
                b"func (s *Store) Key(raw string) string {\n"
                b"    cleaned := strings.TrimSpace(raw)\n"
                b"    return s.prefix + cleaned\n"
                b"}\n"
            ),
            [
                "type Store struct { prefix string }",
                "func (s *Store) Key(raw string) string { ... }",
            ],
            ["strings.TrimSpace"],
        ),
        (
            "src/lib.rs",
            (
                b"pub struct Ledger { cents: i64 }\n"
                b"impl Ledger {\n"
                b"    pub fn apply_fee(&mut self, fee: i64) -> i64 {\n"
                b"        self.cents -= fee;\n"
                b"        self.cents\n"
                b"    }\n"
                b"}\n"
            ),
            [
                "pub struct Ledger { cents: i64 }",
                "pub fn apply_fee(&mut self, fee: i64) -> i64 { ... }",
            ],
            ["self.cents -= fee;"],
        ),
        (
            "src/engine.cpp",
            (
                b"#include <string>\n"
                b"void forward_declare(int step);\n"
                b"class Engine {\n"
                b"public:\n"
                b"    int score(int base) {\n"
                b"        int bonus = base * 2;\n"
                b"        return bonus + 1;\n"
                b"    }\n"
                b"};\n"
            ),
            ["void forward_declare(int step);", "class Engine {", "int score(int base) { ... }"],
            ["int bonus = base * 2;"],
        ),
    ],
)
def test_brace_languages_collapse_bodies_cleanly(
    file_path: str,
    source_bytes: bytes,
    expected_snippets: list[str],
    hidden_snippets: list[str],
) -> None:
    """Collapse TypeScript, Go, Rust, and C++ function bodies -> expect '{ ... }' output."""
    parsed = TreeSitterCodeParser().parse_file(file_path, source_bytes, FIXED_TIMESTAMP)
    text = parsed.file_skeleton.skeleton_text
    for expected in expected_snippets:
        assert expected in text
    for hidden in hidden_snippets:
        assert hidden not in text


def test_python_header_variants_multiline_inline_comment_stubs_and_oneliners() -> None:
    """Handle decorators, multiline headers, inline comments, and stubs -> expect clean text."""
    source = (
        b"class EmptyPolicy(Exception): pass\n\n"
        b"def stub_api(key: str) -> str: ...\n\n"
        b"def one_liner(x: int) -> int: return x + 1\n\n"
        b"@cached\n"
        b"@trace('math')\n"
        b"def commented_fn(x: int) -> int:  # keep header note\n"
        b"    doubled = x * 2\n"
        b"    return doubled\n\n"
        b"def multiline_sig(\n"
        b"    user_id: str,\n"
        b"    retry_limit: int = 3,\n"
        b") -> bool:\n"
        b"    attempts = retry_limit + 1\n"
        b"    return bool(user_id) and attempts > 0\n"
    )
    parsed = TreeSitterCodeParser().parse_file("variants.py", source, FIXED_TIMESTAMP)
    text = parsed.file_skeleton.skeleton_text

    assert "class EmptyPolicy(Exception): pass" in text
    assert "def stub_api(key: str) -> str: ..." in text
    assert "......" not in text
    assert "def one_liner(x: int) -> int: ..." in text
    assert "return x + 1" not in text
    assert (
        "@cached\n@trace('math')\ndef commented_fn(x: int) -> int:  # keep header note\n    ..."
        in text
    )
    assert "doubled = x * 2" not in text
    assert (
        "def multiline_sig(\n    user_id: str,\n    retry_limit: int = 3,\n) -> bool: ..." in text
    )
    assert "attempts = retry_limit + 1" not in text


def test_nested_functions_inside_outer_function_collapse_without_corruption() -> None:
    """Collapse outer Python and JS functions containing nested defs -> expect single '...'."""
    py_source = (
        b"def outer(items: list[int]) -> list[int]:\n"
        b"    def inner(value: int) -> int:\n"
        b"        return value + 10\n"
        b"    return [inner(v) for v in items]\n"
    )
    ts_source = (
        b"export function buildHandler(prefix: string) {\n"
        b"  function format(name: string): string {\n"
        b"    return `${prefix}:${name}`;\n"
        b"  }\n"
        b"  return format;\n"
        b"}\n"
    )
    py_text = TreeSitterCodeParser().parse_file("nest.py", py_source, FIXED_TIMESTAMP).file_skeleton
    ts_text = TreeSitterCodeParser().parse_file("nest.ts", ts_source, FIXED_TIMESTAMP).file_skeleton

    assert py_text.skeleton_text == "def outer(items: list[int]) -> list[int]: ..."
    assert ts_text.skeleton_text == "export function buildHandler(prefix: string) { ... }"


def test_merge_collapse_spans_and_blank_line_compaction_invariants() -> None:
    """Filter invalid/overlapping spans and compact excess blank lines -> expect valid output."""
    assert merge_collapse_spans([], 100) == []
    assert merge_collapse_spans([BodyCollapseSpan(0, 5, "...")], 0) == []

    mixed_spans = [
        BodyCollapseSpan(-1, 5, "bad_neg"),
        BodyCollapseSpan(10, 10, "bad_zero"),
        BodyCollapseSpan(12, 8, "bad_rev"),
        BodyCollapseSpan(25, 45, "bad_oob"),
        BodyCollapseSpan(20, 30, "second"),
        BodyCollapseSpan(10, 30, "nested_drop"),
        BodyCollapseSpan(0, 20, "first_outer"),
        BodyCollapseSpan(15, 25, "partial_overlap"),
    ]
    merged = merge_collapse_spans(mixed_spans, byte_limit=40)
    assert merged == [
        BodyCollapseSpan(0, 20, "first_outer"),
        BodyCollapseSpan(20, 30, "second"),
    ]

    raw = b"line1   \n\n\n\n\nline2\r\n"
    assert render_collapsed_skeleton(raw, []) == "line1\n\n\nline2"
