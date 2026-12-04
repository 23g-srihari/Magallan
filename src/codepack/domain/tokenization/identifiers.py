"""Code-aware identifier splitting and deduplicated FTS5-safe tokenization."""

import re

COMPOUND_TOKEN_PATTERN = re.compile(r"[^\W]+", re.UNICODE)
ALNUM_SEGMENT_PATTERN = re.compile(r"[^\W_]+", re.UNICODE)


def _split_camel_segment(segment: str) -> list[str]:
    if not segment:
        return []
    parts: list[str] = []
    start_idx = 0
    total_len = len(segment)
    for idx in range(1, total_len):
        prev_char = segment[idx - 1]
        curr_char = segment[idx]
        next_char = segment[idx + 1] if idx + 1 < total_len else ""
        starts_camel = (prev_char.islower() or prev_char.isdigit()) and curr_char.isupper()
        ends_acronym = (
            prev_char.isupper() and curr_char.isupper() and bool(next_char) and next_char.islower()
        )
        if starts_camel or ends_acronym:
            parts.append(segment[start_idx:idx].lower())
            start_idx = idx
    parts.append(segment[start_idx:].lower())
    return parts


def split_identifier(identifier: str) -> tuple[str, ...]:
    """Split a code identifier into lowercased sub-tokens in linear O(n) time."""
    if not identifier:
        return ()
    tokens: list[str] = []
    for segment in ALNUM_SEGMENT_PATTERN.findall(identifier):
        tokens.extend(_split_camel_segment(segment))
    return tuple(tokens)


def tokenize_code_text(raw_text: str) -> tuple[str, ...]:
    """Extract lowercase, deduplicated whole and split tokens safe for FTS5 BM25."""
    if not raw_text:
        return ()
    ordered_tokens: dict[str, None] = {}
    for compound_match in COMPOUND_TOKEN_PATTERN.finditer(raw_text):
        cleaned_compound = compound_match.group(0).strip("_")
        if not cleaned_compound:
            continue
        ordered_tokens.setdefault(cleaned_compound.lower(), None)
        for sub_token in split_identifier(cleaned_compound):
            ordered_tokens.setdefault(sub_token, None)
    return tuple(ordered_tokens.keys())
