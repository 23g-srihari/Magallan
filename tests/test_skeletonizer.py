"""Exhaustive edge-case tests for Step 3.3 exact '...' skeletonizer and malformed-code shields."""

from datetime import UTC, datetime

import pytest

from codepack import ConfigurationError, load_settings
from codepack.adapters.parsing import TreeSitterCodeParser
from codepack.adapters.tokens import TiktokenCounter
from codepack.domain.parsing import (
    BodyCollapseSpan,
    build_minified_shield_text,
    is_minified_source,
    merge_collapse_spans,
    render_collapsed_skeleton,
)
from codepack.domain.tokenization import FastTokenEstimator, compute_file_hash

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
    assert len(parsed.symbols) == 13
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


@pytest.mark.parametrize(
    ("file_path", "source_bytes", "expected_fragment"),
    [
        (
            "deploy/config.yaml",
            b"service:\n  name: codepack\n  port: 8080\n  retries: 3\n",
            "port: 8080",
        ),
        (
            "package.json",
            b'{\n  "name": "codepack",\n  "scripts": {\n    "test": "pytest"\n  }\n}\n',
            '"test": "pytest"',
        ),
        (
            "infra/main.tf",
            (
                b'resource "aws_s3_bucket" "logs" {\n'
                b'  bucket = "audit-logs"\n'
                b'  acl    = "private"\n'
                b"}\n"
            ),
            'bucket = "audit-logs"',
        ),
    ],
)
def test_non_collapsing_config_languages_preserve_full_content(
    file_path: str,
    source_bytes: bytes,
    expected_fragment: str,
) -> None:
    """Keep YAML, JSON, and Terraform uncollapsed (collapse_bodies=False) -> expect full keys."""
    parsed = TreeSitterCodeParser().parse_file(file_path, source_bytes, FIXED_TIMESTAMP)
    assert "..." not in parsed.file_skeleton.skeleton_text
    assert expected_fragment in parsed.file_skeleton.skeleton_text


def test_bom_emojis_crlf_and_invalid_utf8_preserve_alignment() -> None:
    """Handle UTF-8 BOM, 4-byte emojis, CRLF, and invalid bytes -> expect clean offsets & no BOM."""
    source = (
        b"\xef\xbb\xbf"
        b"# \xf0\x9f\x94\x90 Vault & \xf0\x9f\x92\xb3 Pay \xff\r\n"
        b"def charge(amount: int) -> int:\r\n"
        b"    fee = amount + 5\r\n"
        b"    return fee\r\n"
    )
    parsed = TreeSitterCodeParser().parse_file("vault.py", source, FIXED_TIMESTAMP)
    skeleton = parsed.file_skeleton

    assert not skeleton.skeleton_text.startswith("\ufeff")
    assert "\ufeff" not in skeleton.skeleton_text
    assert "\r" not in skeleton.skeleton_text
    assert "\ufffd" in skeleton.skeleton_text
    assert "def charge(amount: int) -> int: ..." in skeleton.skeleton_text
    assert "fee = amount + 5" not in skeleton.skeleton_text
    assert skeleton.file_hash == compute_file_hash(source)


def test_broken_syntax_stays_visible_while_healthy_siblings_collapse() -> None:
    """Keep syntax-broken function visible for debugging -> expect healthy siblings collapse."""
    py_source = (
        b"class PaymentFlow:\n"
        b"    def ok_step(self, x: int) -> int:\n"
        b"        secret_hidden = x * 2\n"
        b"        return secret_hidden\n\n"
        b"    @audit\n"
        b"    def broken_step(self, y: int) -> int:\n"
        b"        broken_expr = y +\n\n"
        b"def healthy_after(z: int) -> int:\n"
        b"    hidden_after = z + 9\n"
        b"    return hidden_after\n"
    )
    py_parsed = TreeSitterCodeParser().parse_file("flow.py", py_source, FIXED_TIMESTAMP)
    py_text = py_parsed.file_skeleton.skeleton_text

    assert py_parsed.is_partial is True
    assert py_parsed.parse_errors >= 1
    assert "def ok_step(self, x: int) -> int: ..." in py_text
    assert "secret_hidden" not in py_text
    assert "@audit" in py_text
    assert "broken_expr = y +" in py_text
    assert "def healthy_after(z: int) -> int: ..." in py_text
    assert "hidden_after" not in py_text

    ts_source = (
        b"function okHelper(n: number): number {\n"
        b"  const internal = n + 1;\n"
        b"  return internal;\n"
        b"}\n"
        b"function brokenHelper(n: number): number {\n"
        b"  const syntax_bug = ;\n"
        b"}\n"
    )
    ts_parsed = TreeSitterCodeParser().parse_file("flow.ts", ts_source, FIXED_TIMESTAMP)
    assert ts_parsed.is_partial is True
    assert "function okHelper(n: number): number { ... }" in ts_parsed.file_skeleton.skeleton_text
    assert "const internal = n + 1;" not in ts_parsed.file_skeleton.skeleton_text
    assert "const syntax_bug = ;" in ts_parsed.file_skeleton.skeleton_text


@pytest.mark.parametrize(
    ("raw_bytes", "expected_lines"),
    [
        (b"", 0),
        (b"   \n\t\n  \n", 3),
        (b"\xef\xbb\xbf", 1),
        (b"\xef\xbb\xbf   \n", 1),
    ],
)
def test_empty_whitespace_and_bom_only_files_return_zero_tokens(
    raw_bytes: bytes, expected_lines: int
) -> None:
    """Parse empty, whitespace-only, and BOM-only files -> expect '' skeleton and 0 tokens."""
    parser = TreeSitterCodeParser(token_counter=TiktokenCounter())
    parsed = parser.parse_file("empty.py", raw_bytes, FIXED_TIMESTAMP)
    assert parsed.file_skeleton.skeleton_text == ""
    assert parsed.file_skeleton.token_count == 0
    assert parsed.file_skeleton.line_count == expected_lines
    assert parsed.symbols == ()
    assert parsed.is_partial is False


def test_minified_shield_distinguishes_normal_long_svg_line_from_real_bundles() -> None:
    """Avoid false positive on 1 long line while shielding bundles -> expect exact behavior."""
    assert is_minified_source(b"") is False
    assert is_minified_source(b"   \n\t ") is False

    normal_file_with_svg = (
        ("\n".join(f"def helper_{i}() -> int:\n    return {i}" for i in range(30)))
        + '\nICON_SVG = "'
        + ("M10 10 L20 20 " * 250)
        + '"\n'
    ).encode("utf-8")
    assert is_minified_source(normal_file_with_svg) is False
    normal_parsed = TreeSitterCodeParser().parse_file(
        "icons.py", normal_file_with_svg, FIXED_TIMESTAMP
    )
    assert "[CodePack minified-file shield]" not in normal_parsed.file_skeleton.skeleton_text
    assert "def helper_0() -> int: ..." in normal_parsed.file_skeleton.skeleton_text

    single_line_bundle = b"\xef\xbb\xbffunction a(n){return n+1};" + (b"x=x+1;" * 500)
    assert is_minified_source(single_line_bundle) is True
    bundle_parsed = TreeSitterCodeParser().parse_file(
        "dist/app.min.js", single_line_bundle, FIXED_TIMESTAMP
    )
    bundle_text = bundle_parsed.file_skeleton.skeleton_text
    assert bundle_text.startswith("// [CodePack minified-file shield]")
    assert "\ufeff" not in bundle_text
    assert len(bundle_text) < 400

    dense_multiline_bundle = b"\n".join((b"const v=1;" * 100) for _ in range(5))
    assert is_minified_source(dense_multiline_bundle) is True
    assert build_minified_shield_text(b"\xef\xbb\xbf   ", 1) == (
        "// [CodePack minified-file shield] 3 bytes across 1 lines."
    )


@pytest.mark.parametrize("counter_kind", ["fast", "tiktoken"])
def test_giant_file_respects_skeleton_max_tokens_hard_cap(counter_kind: str) -> None:
    """Parse 350-function module with cap=128 -> expect hard cap across both counters."""
    huge_source = "\n\n".join(
        f"def handler_operation_{i}(account_id: str, delta: int) -> int:\n    return delta + {i}"
        for i in range(350)
    ).encode("utf-8")
    counter = FastTokenEstimator() if counter_kind == "fast" else TiktokenCounter()
    settings = load_settings({"skeleton_max_tokens": 128})
    parser = TreeSitterCodeParser(settings=settings, token_counter=counter)

    parsed = parser.parse_file("giant.py", huge_source, FIXED_TIMESTAMP)
    skeleton = parsed.file_skeleton

    assert skeleton.token_count <= 128
    assert counter.count_tokens(skeleton.skeleton_text) == skeleton.token_count
    assert counter.count_tokens(skeleton.skeleton_text) <= 128
    assert skeleton.skeleton_text.endswith("... (truncated)")
    assert len(parsed.symbols) == 350
