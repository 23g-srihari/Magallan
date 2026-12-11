"""Pure Smart Short-Card text formatting and sanitization for symbol and query embeddings."""

from collections.abc import Sequence

from magallan.domain.contracts import SymbolChunk
from magallan.domain.retrieval.short_card_hints import (
    compact_code_preview,
    compact_path_for_card,
    compact_signature_for_card,
    extract_call_names,
    extract_error_names,
    resolve_comment_prefixes,
    sanitize_text_for_model,
    summarize_docstring,
    truncate_word_safe,
)
from magallan.domain.retrieval.short_card_rules import MIN_CODE_REMAINING_CHARS

DEFAULT_SYMBOL_TEXT_MAX_CHARS = 400
MIN_SYMBOL_TEXT_MAX_CHARS = 64
MAX_DOC_SUMMARY_CHARS = 100
MAX_SHORT_CARD_PATH_CHARS = 72
MAX_SHORT_CARD_SIGNATURE_CHARS = 130
MIN_HINT_LINE_CHARS = 16
DOC_SECTION_CUTOFF_SCALE = 4


def _validate_max_chars(max_chars: int) -> int:
    if isinstance(max_chars, bool) or not isinstance(max_chars, int):
        raise ValueError("max_chars must be an integer.")
    if max_chars < MIN_SYMBOL_TEXT_MAX_CHARS:
        raise ValueError(f"max_chars must be >= {MIN_SYMBOL_TEXT_MAX_CHARS}.")
    return max_chars


def sanitize_embedding_text(raw_text: str) -> str:
    """Strip unsafe control characters and broken UTF surrogates before tokenization."""
    return sanitize_text_for_model(raw_text)


def _fit_hint_line(candidate_line: str, available_chars: int) -> str:
    if len(candidate_line) <= available_chars:
        return candidate_line
    if (
        not candidate_line.startswith(("Calls: ", "Errors: "))
        or available_chars < MIN_HINT_LINE_CHARS
    ):
        return ""
    prefix, raw_csv = candidate_line.split(": ", maxsplit=1)
    kept_tokens: list[str] = []
    running = len(prefix) + 2
    for token in raw_csv.split(", "):
        needed = len(token) + (2 if kept_tokens else 0)
        if running + needed > available_chars:
            break
        kept_tokens.append(token)
        running += needed
    return f"{prefix}: {', '.join(kept_tokens)}" if kept_tokens else ""


def _build_metadata_lines(
    symbol: SymbolChunk,
    bounded_chars: int,
    calls_hint: Sequence[str],
    sanitized_body: str,
    comment_prefixes: Sequence[str],
) -> tuple[list[str], str, str]:
    clean_sig = compact_signature_for_card(symbol.signature, comment_prefixes)
    is_compact = bounded_chars <= DEFAULT_SYMBOL_TEXT_MAX_CHARS
    sig_limit = MAX_SHORT_CARD_SIGNATURE_CHARS if is_compact else bounded_chars // 2
    compact_sig = truncate_word_safe(clean_sig, sig_limit)
    compact_path = compact_path_for_card(
        symbol.file_path, MAX_SHORT_CARD_PATH_CHARS if is_compact else bounded_chars // 3
    )
    doc_limit = min(
        MAX_DOC_SUMMARY_CHARS,
        max(MIN_CODE_REMAINING_CHARS, bounded_chars // DOC_SECTION_CUTOFF_SCALE),
    )
    doc_summary = summarize_docstring(symbol.docstring, doc_limit, comment_prefixes)
    errors = extract_error_names(sanitized_body)
    calls = extract_call_names(sanitized_body, symbol.name, calls_hint, frozenset(errors))
    lines = [
        f"Language: {sanitize_embedding_text(symbol.language).strip()}",
        f"File: {compact_path}",
        f"Symbol: {sanitize_embedding_text(symbol.qualified_name).strip()} ({symbol.kind.value})",
        f"Signature: {compact_sig}",
    ]
    if doc_summary:
        lines.append(f"Docstring: {doc_summary}")
    if calls:
        lines.append(f"Calls: {', '.join(calls)}")
    if errors:
        lines.append(f"Errors: {', '.join(errors)}")
    return lines, clean_sig, sanitize_embedding_text(symbol.docstring).strip()


def format_symbol_embedding_text(
    symbol: SymbolChunk,
    max_chars: int = DEFAULT_SYMBOL_TEXT_MAX_CHARS,
    calls_hint: Sequence[str] = (),
) -> str:
    """Build a Smart Short Card combining metadata, docstring summary, calls, errors, and code."""
    bounded_chars = _validate_max_chars(max_chars)
    sanitized_body = sanitize_embedding_text(symbol.body).strip()
    comment_prefixes = resolve_comment_prefixes(symbol.language)
    lines, clean_sig, clean_doc = _build_metadata_lines(
        symbol, bounded_chars, calls_hint, sanitized_body, comment_prefixes
    )
    assembled: list[str] = [lines[0]]
    running_len = len(lines[0])
    for extra_line in lines[1:]:
        available = bounded_chars - running_len - 1
        fitted = _fit_hint_line(extra_line, available)
        if fitted:
            assembled.append(fitted)
            running_len += 1 + len(fitted)
    header_text = "\n".join(assembled)
    if len(header_text) >= bounded_chars:
        return header_text[:bounded_chars].rstrip()
    body_prefix = "\nCode:\n"
    remaining_chars = bounded_chars - len(header_text) - len(body_prefix)
    if remaining_chars < MIN_CODE_REMAINING_CHARS:
        return header_text
    code_preview = compact_code_preview(sanitized_body, clean_sig, clean_doc, comment_prefixes)
    if not code_preview:
        return header_text
    if len(code_preview) <= remaining_chars:
        return f"{header_text}{body_prefix}{code_preview}"
    return f"{header_text}{body_prefix}{code_preview[:remaining_chars].rstrip()}"


def format_query_embedding_text(
    query: str,
    max_chars: int = DEFAULT_SYMBOL_TEXT_MAX_CHARS,
) -> str:
    """Validate, sanitize, and bound a semantic search query string."""
    bounded_chars = _validate_max_chars(max_chars)
    clean_query = sanitize_embedding_text(query).strip()
    if not clean_query:
        raise ValueError("Embedding query must not be blank.")
    if len(clean_query) <= bounded_chars:
        return clean_query
    bounded_query = clean_query[:bounded_chars].rstrip()
    if not bounded_query:
        raise ValueError("Embedding query must not be blank.")
    return bounded_query
