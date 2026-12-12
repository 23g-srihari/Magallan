"""Shared token-budget assembly, truncation, and path classification helpers."""

from collections.abc import Sequence

from magallan.config import DEFAULT_MAX_TOKENS, MAX_PACK_TOKENS, MIN_PACK_TOKENS
from magallan.domain.contracts import SymbolChunk, require_strict_int
from magallan.domain.tokenization import FastTokenEstimator
from magallan.ports.tokens import TokenCounter

ZOOM_TRUNCATION_MARKER = "\n... [truncated]"
MIN_TRUNCATED_CONTENT_TOKENS = 8
MAX_SIGNATURE_HINT_CHARS = 84


def resolve_zoom_counter(token_counter: TokenCounter | None) -> TokenCounter:
    """Return the supplied TokenCounter or fallback FastTokenEstimator."""
    return token_counter or FastTokenEstimator()


def validate_zoom_budget(max_tokens: int | None) -> int:
    """Validate and bound max_tokens strictly within MIN_PACK_TOKENS..MAX_PACK_TOKENS."""
    budget = DEFAULT_MAX_TOKENS if max_tokens is None else max_tokens
    checked = require_strict_int(budget, "max_tokens", minimum=MIN_PACK_TOKENS)
    if checked > MAX_PACK_TOKENS:
        raise ValueError(f"max_tokens must not exceed {MAX_PACK_TOKENS}.")
    return checked


def truncate_text_block(text: str, budget_tokens: int, counter: TokenCounter) -> str:
    """Truncate a giant text or code block cleanly with an explicit marker inside budget."""
    if not text.strip():
        return ""
    if counter.count_tokens(text) <= budget_tokens:
        return text
    marker_tokens = counter.count_tokens(ZOOM_TRUNCATION_MARKER)
    available = budget_tokens - marker_tokens
    if available < MIN_TRUNCATED_CONTENT_TOKENS:
        return counter.truncate_to_tokens(text, max(1, budget_tokens)).rstrip()
    sliced = counter.truncate_to_tokens(text, available).rstrip()
    if not sliced:
        return ""
    return f"{sliced}{ZOOM_TRUNCATION_MARKER}"


def assemble_budgeted_sections(
    header: str,
    sections: Sequence[str],
    max_tokens: int,
    counter: TokenCounter,
) -> tuple[str, int, int]:
    """Assemble header and optional sections strictly within max_tokens, counting omissions."""
    kept: list[str] = [header]
    omitted = 0
    for idx, section in enumerate(sections):
        if not section.strip():
            continue
        candidate = "\n\n".join([*kept, section])
        if counter.count_tokens(candidate) <= max_tokens:
            kept.append(section)
            continue
        omitted = sum(1 for entry in sections[idx:] if entry.strip())
        break
    rendered = "\n\n".join(kept)
    if counter.count_tokens(rendered) > max_tokens:
        rendered = counter.truncate_to_tokens(rendered, max_tokens).rstrip()
    return rendered, counter.count_tokens(rendered), omitted


def assemble_budgeted_lines(
    header_lines: Sequence[str],
    candidate_lines: Sequence[str],
    max_tokens: int,
    counter: TokenCounter,
    omitted_label: str = "items",
) -> tuple[str, int, int]:
    """Append ordered detail lines up to max_tokens and summarize any omitted tail cleanly."""
    header_text = "\n".join(header_lines)
    if not candidate_lines:
        bounded = _bound_text(header_text, max_tokens, counter)
        return bounded, counter.count_tokens(bounded), 0
    kept: list[str] = []
    for idx, line in enumerate(candidate_lines):
        remaining = len(candidate_lines) - (idx + 1)
        trial_lines = [*header_lines, *kept, line]
        if remaining > 0:
            trial_lines.append(f"... (+{remaining} more {omitted_label} omitted)")
        trial_text = "\n".join(trial_lines)
        if counter.count_tokens(trial_text) <= max_tokens:
            kept.append(line)
            continue
        break
    omitted = len(candidate_lines) - len(kept)
    final_lines = [*header_lines, *kept]
    if omitted > 0:
        final_lines.append(f"... (+{omitted} more {omitted_label} omitted)")
    final_text = _bound_text("\n".join(final_lines), max_tokens, counter)
    return final_text, counter.count_tokens(final_text), omitted


def _bound_text(text: str, max_tokens: int, counter: TokenCounter) -> str:
    if counter.count_tokens(text) <= max_tokens:
        return text
    return counter.truncate_to_tokens(text, max_tokens).rstrip()


def first_docstring_line(docstring: str, max_chars: int = 96) -> str:
    """Return a clean single-line summary from a symbol docstring, clipped to max_chars."""
    for raw_line in docstring.splitlines():
        cleaned = " ".join(raw_line.strip().split())
        if cleaned:
            if len(cleaned) <= max_chars:
                return cleaned
            return cleaned[: max_chars - 3].rstrip() + "..."
    return ""


def format_compact_symbol_hint(symbol: SymbolChunk) -> str:
    """Render concise name/signature plus 1-line docstring so opaque filenames self-explain."""
    sig = " ".join(symbol.signature.strip().split())
    if len(sig) > MAX_SIGNATURE_HINT_CHARS:
        sig = sig[: MAX_SIGNATURE_HINT_CHARS - 3].rstrip() + "..."
    doc = first_docstring_line(symbol.docstring, max_chars=80)
    prefix = (
        f"`{symbol.qualified_name}` "
        if symbol.qualified_name and symbol.qualified_name != symbol.name
        else ""
    )
    label = f"{prefix}`{sig or symbol.qualified_name}`"
    if doc:
        return f"{label} — {doc}"
    return label


def is_test_file_path(file_path: str) -> bool:
    """Return True when file_path belongs to a test suite directory or test filename."""
    lowered = file_path.replace("\\", "/").lower()
    parts = [part for part in lowered.split("/") if part]
    if any(part in {"tests", "test", "__tests__", "spec", "specs"} for part in parts[:-1]):
        return True
    filename = parts[-1] if parts else lowered
    return (
        filename.startswith("test_")
        or filename.endswith(("_test.py", "_test.go"))
        or ".test." in filename
        or ".spec." in filename
    )
