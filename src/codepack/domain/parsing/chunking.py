"""Pure AST sub-block windowing, signature cleanup, and docstring extraction helpers."""

from collections.abc import Sequence
from dataclasses import dataclass

from codepack.domain.contracts import require_strict_int

MIN_DOCSTRING_CHARS = 2
TRIPLE_QUOTE_LEN = 3
CLOSING_COMMENT_MARKERS = ("-->", "*)", "*/")
EMPTY_BORDER_LINES = frozenset({"/**", "/*", "*/", "*", "<!--", "-->", "(*", "*)"})


@dataclass(frozen=True, slots=True)
class AstBlockSpan:
    """Measured byte and line span of an inner AST block inside a giant symbol."""

    start_byte: int
    end_byte: int
    start_line: int
    end_line: int
    token_count: int


def group_ast_subblocks(
    block_spans: Sequence[AstBlockSpan],
    max_tokens: int,
) -> list[tuple[int, int, int, int]]:
    """Group consecutive AST block spans into bounded windows without slicing statements."""
    budget = require_strict_int(max_tokens, "max_tokens", minimum=1)
    if not block_spans:
        return []
    windows: list[tuple[int, int, int, int]] = []
    win_start_byte = block_spans[0].start_byte
    win_end_byte = block_spans[0].end_byte
    win_start_line = block_spans[0].start_line
    win_end_line = block_spans[0].end_line
    win_tokens = block_spans[0].token_count
    for span in block_spans[1:]:
        if win_tokens + span.token_count <= budget:
            win_end_byte = max(win_end_byte, span.end_byte)
            win_end_line = max(win_end_line, span.end_line)
            win_tokens += span.token_count
            continue
        windows.append((win_start_byte, win_end_byte, win_start_line, win_end_line))
        win_start_byte = span.start_byte
        win_end_byte = span.end_byte
        win_start_line = span.start_line
        win_end_line = span.end_line
        win_tokens = span.token_count
    windows.append((win_start_byte, win_end_byte, win_start_line, win_end_line))
    return windows


def extract_symbol_signature(symbol_text: str, body_offset: int | None) -> str:
    """Extract a clean single-header or decorated signature before a symbol body."""
    if not symbol_text.strip():
        return ""
    if body_offset is not None and 0 < body_offset <= len(symbol_text):
        header_raw = symbol_text[:body_offset].rstrip()
        header_clean = header_raw.rstrip("{").strip()
        if header_clean:
            return header_clean
    first_non_empty = next((line.strip() for line in symbol_text.splitlines() if line.strip()), "")
    return first_non_empty.rstrip("{").strip()


def clean_comment_lines(raw_lines: Sequence[str], comment_prefixes: tuple[str, ...]) -> str:
    """Normalize leading doc-comment blocks across all supported comment syntaxes."""
    cleaned_lines: list[str] = []
    ordered_prefixes = sorted(comment_prefixes, key=len, reverse=True)
    for raw_line in raw_lines:
        stripped = raw_line.strip()
        if stripped in EMPTY_BORDER_LINES:
            continue
        for prefix in ordered_prefixes:
            if stripped.startswith(prefix):
                marker_chars = f"{prefix[0]}/!*"
                stripped = stripped[len(prefix) :].lstrip(marker_chars).strip()
                break
        if stripped.startswith("*"):
            stripped = stripped.lstrip("*").strip()
        for closing_marker in CLOSING_COMMENT_MARKERS:
            if stripped.endswith(closing_marker):
                stripped = stripped[: -len(closing_marker)].strip()
                break
        if stripped:
            cleaned_lines.append(stripped)
    return "\n".join(cleaned_lines)


def strip_python_string_quotes(raw_literal: str) -> str:
    """Extract clean text from a Python string literal node."""
    trimmed = raw_literal.strip()
    if len(trimmed) < MIN_DOCSTRING_CHARS:
        return ""
    quote_start = 0
    while quote_start < len(trimmed) and trimmed[quote_start].lower() in {"r", "u", "f", "b"}:
        quote_start += 1
    quoted = trimmed[quote_start:]
    for triple_quote in ('"""', "'''"):
        if (
            quoted.startswith(triple_quote)
            and quoted.endswith(triple_quote)
            and len(quoted) >= TRIPLE_QUOTE_LEN * 2
        ):
            return quoted[TRIPLE_QUOTE_LEN:-TRIPLE_QUOTE_LEN].strip()
    for single_quote in ('"', "'"):
        if (
            quoted.startswith(single_quote)
            and quoted.endswith(single_quote)
            and len(quoted) >= MIN_DOCSTRING_CHARS
        ):
            return quoted[1:-1].strip()
    return ""
