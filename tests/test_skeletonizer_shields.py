"""Shield, BOM, malformed-syntax, minified, and token-cap tests for Step 3.3 skeletonizer."""

from datetime import UTC, datetime

import pytest

from magallan import load_settings
from magallan.adapters.parsing import TreeSitterCodeParser
from magallan.adapters.tokens import TiktokenCounter
from magallan.domain.parsing import build_minified_shield_text, is_minified_source
from magallan.domain.tokenization import FastTokenEstimator, compute_file_hash

FIXED_TIMESTAMP = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("file_path", "source_bytes", "expected_fragment"),
    [
        (
            "deploy/config.yaml",
            b"service:\n  name: magallan\n  port: 8080\n  retries: 3\n",
            "port: 8080",
        ),
        (
            "package.json",
            b'{\n  "name": "magallan",\n  "scripts": {\n    "test": "pytest"\n  }\n}\n',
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
    assert "[Magallan minified-file shield]" not in normal_parsed.file_skeleton.skeleton_text
    assert "def helper_0() -> int: ..." in normal_parsed.file_skeleton.skeleton_text

    single_line_bundle = b"\xef\xbb\xbffunction a(n){return n+1};" + (b"x=x+1;" * 500)
    assert is_minified_source(single_line_bundle) is True
    bundle_parsed = TreeSitterCodeParser().parse_file(
        "dist/app.min.js", single_line_bundle, FIXED_TIMESTAMP
    )
    bundle_text = bundle_parsed.file_skeleton.skeleton_text
    assert bundle_text.startswith("// [Magallan minified-file shield]")
    assert "\ufeff" not in bundle_text
    assert len(bundle_text) < 400

    dense_multiline_bundle = b"\n".join((b"const v=1;" * 100) for _ in range(5))
    assert is_minified_source(dense_multiline_bundle) is True
    assert build_minified_shield_text(b"\xef\xbb\xbf   ", 1) == (
        "// [Magallan minified-file shield] 3 bytes across 1 lines."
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
