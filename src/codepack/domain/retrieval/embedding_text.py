"""Pure high-signal text formatting and sanitization for symbol and query embeddings."""

import unicodedata

from codepack.domain.contracts import SymbolChunk

DEFAULT_SYMBOL_TEXT_MAX_CHARS = 2000
MIN_SYMBOL_TEXT_MAX_CHARS = 64
ALLOWED_CONTROL_CHARS = frozenset({"\n", "\t"})


def _validate_max_chars(max_chars: int) -> int:
    if isinstance(max_chars, bool) or not isinstance(max_chars, int):
        raise ValueError("max_chars must be an integer.")
    if max_chars < MIN_SYMBOL_TEXT_MAX_CHARS:
        raise ValueError(f"max_chars must be >= {MIN_SYMBOL_TEXT_MAX_CHARS}.")
    return max_chars


def sanitize_embedding_text(raw_text: str) -> str:
    """Strip unsafe control characters and broken UTF surrogates before tokenization."""
    if not isinstance(raw_text, str):
        raise TypeError("Embedding input text must be a str.")
    safe_utf8 = raw_text.encode("utf-8", errors="replace").decode("utf-8")
    normalized_newlines = safe_utf8.replace("\r\n", "\n").replace("\r", "\n")
    filtered_chars: list[str] = []
    for char in normalized_newlines:
        if char in ALLOWED_CONTROL_CHARS or unicodedata.category(char) != "Cc":
            filtered_chars.append(char)
    return "".join(filtered_chars)


def format_symbol_embedding_text(
    symbol: SymbolChunk,
    max_chars: int = DEFAULT_SYMBOL_TEXT_MAX_CHARS,
) -> str:
    """Build a compact, bounded signature + docstring + body text card for a SymbolChunk."""
    bounded_chars = _validate_max_chars(max_chars)
    header_lines = [
        f"Language: {sanitize_embedding_text(symbol.language).strip()}",
        f"File: {sanitize_embedding_text(symbol.file_path).strip()}",
        f"Symbol: {sanitize_embedding_text(symbol.qualified_name).strip()} ({symbol.kind.value})",
        f"Signature: {sanitize_embedding_text(symbol.signature).strip()}",
    ]
    clean_docstring = sanitize_embedding_text(symbol.docstring).strip()
    if clean_docstring:
        header_lines.append(f"Docstring: {clean_docstring}")
    header_text = "\n".join(header_lines)
    if len(header_text) >= bounded_chars:
        return header_text[:bounded_chars].rstrip()
    clean_body = sanitize_embedding_text(symbol.body).strip()
    body_prefix = "\nCode:\n"
    remaining_chars = bounded_chars - len(header_text) - len(body_prefix)
    if remaining_chars <= 0 or not clean_body:
        return header_text
    if len(clean_body) <= remaining_chars:
        return f"{header_text}{body_prefix}{clean_body}"
    return f"{header_text}{body_prefix}{clean_body[:remaining_chars].rstrip()}"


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
