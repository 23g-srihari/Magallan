"""Pure 118-language Smart Short-Card extraction helpers for docstrings, calls, errors, and code."""

import unicodedata
from collections.abc import Sequence

from magallan.domain.parsing.chunking import CLOSING_COMMENT_MARKERS, EMPTY_BORDER_LINES
from magallan.domain.parsing.languages import LANGUAGE_SPECS
from magallan.domain.retrieval.short_card_rules import (
    ALLOWED_CONTROL_CHARS,
    BLOCK_COMMENT_CONTINUATIONS,
    CALL_GENERIC_PATTERN,
    CALL_TARGET_PATTERN,
    DECLARATION_LINE_PREFIXES,
    DOC_ABBREVIATION_SUFFIXES,
    DOC_SECTION_PATTERN,
    DOC_XML_TAG_PATTERN,
    ERROR_NAME_PATTERN,
    FALLBACK_COMMENT_PREFIXES,
    LOG_LINE_PREFIXES,
    MAX_CALL_HINTS,
    MAX_ERROR_HINTS,
    MIN_CALL_NAME_CHARS,
    MIN_CODE_REMAINING_CHARS,
    MIN_SIGNATURE_PREFIX_CHARS,
    NON_CALL_IDENTIFIERS,
    SENTENCE_BOUNDARY_PATTERN,
)


def resolve_comment_prefixes(language: str) -> tuple[str, ...]:
    """Resolve comment prefixes declaratively from the registered language grammar profile."""
    spec = LANGUAGE_SPECS.get(language.casefold().strip())
    if spec is None:
        return FALLBACK_COMMENT_PREFIXES
    merged = dict.fromkeys((*spec.profile.comment_prefixes, *BLOCK_COMMENT_CONTINUATIONS))
    return tuple(merged.keys())


def sanitize_text_for_model(raw_text: str) -> str:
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


def truncate_word_safe(raw_text: str, limit: int) -> str:
    """Truncate text to at most limit chars while preferring clean word boundaries."""
    if limit <= 0:
        return ""
    if len(raw_text) <= limit:
        return raw_text.rstrip()
    sliced = raw_text[:limit].rstrip()
    if " " in sliced and limit > MIN_CODE_REMAINING_CHARS:
        word_boundary = sliced.rsplit(" ", maxsplit=1)[0].rstrip()
        if len(word_boundary) >= limit // 2:
            return word_boundary
    return sliced


def compact_path_for_card(raw_path: str, limit: int) -> str:
    """Keep trailing repo segments intact with '.../' prefix when paths exceed limit."""
    clean_path = sanitize_text_for_model(raw_path).strip().replace("\\", "/")
    if len(clean_path) <= limit:
        return clean_path
    parts = [segment for segment in clean_path.split("/") if segment]
    kept: list[str] = []
    running_len = len("...")
    for segment in reversed(parts):
        needed = len(segment) + 1
        if running_len + needed > limit:
            break
        kept.append(segment)
        running_len += needed
    if not kept:
        return clean_path[-limit:]
    return f".../{'/'.join(reversed(kept))}"


def compact_signature_for_card(
    raw_signature: str,
    comment_prefixes: Sequence[str] = FALLBACK_COMMENT_PREFIXES,
) -> str:
    """Strip comment-only lines (e.g., Rust /// docs) and collapse signature whitespace."""
    sanitized = sanitize_text_for_model(raw_signature)
    kept_tokens: list[str] = []
    for raw_line in sanitized.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped in EMPTY_BORDER_LINES:
            continue
        if any(stripped.startswith(prefix) for prefix in comment_prefixes):
            continue
        kept_tokens.extend(stripped.split())
    return " ".join(kept_tokens) if kept_tokens else " ".join(sanitized.split())


def _strip_line_comment_markers(raw_line: str, ordered_prefixes: Sequence[str]) -> str:
    stripped = raw_line.strip()
    if not stripped or stripped in EMPTY_BORDER_LINES:
        return ""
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
    return stripped


def _normalize_doc_block(raw_docstring: str, comment_prefixes: Sequence[str]) -> str:
    cleaned_raw = sanitize_text_for_model(raw_docstring).strip().strip("\"'`")
    if not cleaned_raw:
        return ""
    ordered_prefixes = sorted(comment_prefixes, key=len, reverse=True)
    normalized_lines: list[str] = []
    started = False
    for raw_line in cleaned_raw.splitlines():
        line_text = _strip_line_comment_markers(raw_line, ordered_prefixes)
        if not started and not line_text:
            continue
        started = True
        normalized_lines.append(line_text)
    return "\n".join(normalized_lines).strip()


def _extract_first_sentence(collapsed_text: str) -> str:
    for match in SENTENCE_BOUNDARY_PATTERN.finditer(collapsed_text):
        prefix = collapsed_text[: match.start() + 1]
        if any(prefix.casefold().endswith(abbrev) for abbrev in DOC_ABBREVIATION_SUFFIXES):
            continue
        return prefix.strip()
    return collapsed_text


def summarize_docstring(
    raw_docstring: str,
    max_doc_chars: int,
    comment_prefixes: Sequence[str] = FALLBACK_COMMENT_PREFIXES,
) -> str:
    """Extract a concise single-sentence docstring summary capped at max_doc_chars."""
    clean_doc = _normalize_doc_block(raw_docstring, comment_prefixes)
    if not clean_doc:
        return ""
    section_match = DOC_SECTION_PATTERN.search(clean_doc)
    if section_match is not None:
        clean_doc = clean_doc[: section_match.start()].strip()
    clean_doc = DOC_XML_TAG_PATTERN.sub(" ", clean_doc).strip()
    first_para = clean_doc.split("\n\n", maxsplit=1)[0].strip()
    if not first_para:
        return ""
    collapsed = " ".join(first_para.split())
    first_sentence = _extract_first_sentence(collapsed)
    return truncate_word_safe(first_sentence, max_doc_chars)


def extract_error_names(sanitized_body: str) -> tuple[str, ...]:
    """Extract unique exception or error identifiers raised or handled inside a body."""
    errors: dict[str, None] = {}
    for match in ERROR_NAME_PATTERN.finditer(sanitized_body):
        raw_name = match.group(1) or match.group(2) or match.group(3) or ""
        trimmed_name = raw_name.strip().rstrip(",;:{()")
        short_name = trimmed_name.rsplit(".", maxsplit=1)[-1].rsplit("::", maxsplit=1)[-1]
        if short_name and short_name[0].isupper():
            errors.setdefault(short_name, None)
        if len(errors) >= MAX_ERROR_HINTS:
            break
    return tuple(errors.keys())


def extract_call_names(
    sanitized_body: str,
    own_name: str,
    calls_hint: Sequence[str],
    excluded_errors: frozenset[str],
) -> tuple[str, ...]:
    """Extract top callee identifiers excluding own name, keywords, logs, and errors."""
    own_base = (
        own_name.casefold()
        .split("#part_", maxsplit=1)[0]
        .rsplit(".", maxsplit=1)[-1]
        .rsplit("::", maxsplit=1)[-1]
    )
    calls: dict[str, None] = {}
    candidates = (
        [sanitize_text_for_model(entry).strip() for entry in calls_hint]
        if calls_hint
        else [match.group(1) for match in CALL_TARGET_PATTERN.finditer(sanitized_body)]
    )
    for raw_call in candidates:
        no_args = raw_call.split("(", maxsplit=1)[0].strip()
        no_generics = CALL_GENERIC_PATTERN.sub("", no_args)
        short_call = (
            no_generics.rsplit(".", maxsplit=1)[-1]
            .rsplit("::", maxsplit=1)[-1]
            .rsplit("->", maxsplit=1)[-1]
            .strip()
        )
        if not short_call or len(short_call) < MIN_CALL_NAME_CHARS or short_call in excluded_errors:
            continue
        lowered = short_call.casefold()
        if lowered == own_base or lowered in NON_CALL_IDENTIFIERS:
            continue
        calls.setdefault(short_call, None)
        if len(calls) >= MAX_CALL_HINTS:
            break
    return tuple(calls.keys())


def _is_skippable_code_line(
    stripped: str,
    *,
    seen_code: bool,
    clean_signature: str,
    comment_prefixes: Sequence[str],
) -> bool:
    if not stripped or stripped in EMPTY_BORDER_LINES:
        return True
    if any(stripped.startswith(prefix) for prefix in comment_prefixes):
        return True
    if seen_code:
        return False
    is_attr = stripped.startswith(("@", "#[", "#![")) or (
        stripped.startswith("[") and stripped.endswith("]")
    )
    if (
        stripped in {"{", ")"}
        or is_attr
        or stripped.casefold().startswith(DECLARATION_LINE_PREFIXES)
    ):
        return True
    sig_head = clean_signature.rstrip(":{= \t").strip()
    line_head = stripped.rstrip(":{= \t").strip()
    if not sig_head or not line_head:
        return False
    return (len(line_head) >= MIN_SIGNATURE_PREFIX_CHARS or line_head.startswith(")")) and (
        line_head in sig_head
    )


def _step_docstring_fence(stripped: str, active_fence: str | None) -> tuple[bool, str | None]:
    if active_fence is not None:
        return True, (None if active_fence in stripped else active_fence)
    probe = stripped[1:] if stripped[:1] in {"r", "R", "u", "U"} else stripped
    for fence in ('"""', "'''"):
        if probe.startswith(fence):
            closes_inline = fence in probe[len(fence) :]
            return True, (None if closes_inline else fence)
    return False, None


def compact_code_preview(
    sanitized_body: str,
    clean_signature: str,
    clean_docstring: str,
    comment_prefixes: Sequence[str] = FALLBACK_COMMENT_PREFIXES,
) -> str:
    """Strip declaration headers, comments, docstrings, and log noise from body snippet."""
    doc_first_line = clean_docstring.splitlines()[0].strip() if clean_docstring else ""
    kept_lines: list[str] = []
    active_fence: str | None = None
    for raw_line in sanitized_body.splitlines():
        stripped = raw_line.strip()
        if not kept_lines:
            in_doc, active_fence = _step_docstring_fence(stripped, active_fence)
            if in_doc:
                continue
        if _is_skippable_code_line(
            stripped,
            seen_code=bool(kept_lines),
            clean_signature=clean_signature,
            comment_prefixes=comment_prefixes,
        ):
            continue
        if doc_first_line and doc_first_line in stripped.strip("\"'"):
            continue
        kept_lines.append(stripped)
    non_log = [line for line in kept_lines if not line.casefold().startswith(LOG_LINE_PREFIXES)]
    chosen = non_log or kept_lines
    return "\n".join(chosen) if chosen else " ".join(sanitized_body.split())
