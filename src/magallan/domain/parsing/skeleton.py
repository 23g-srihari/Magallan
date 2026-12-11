"""Pure byte-stitching file skeletonizer and minified-code shield helpers."""

from collections.abc import Sequence
from dataclasses import dataclass

UTF8_BOM_BYTES = b"\xef\xbb\xbf"
MINIFIED_SINGLE_LINE_BYTES = 2048
MINIFIED_AVG_WITH_LONG_LINE_BYTES = 256
MINIFIED_MIN_TOTAL_BYTES = 2048
MINIFIED_FULL_AVG_BYTES = 500
MINIFIED_PREVIEW_CHARS = 240
EXCESS_BLANK_LINE_RUN = 2


@dataclass(frozen=True, slots=True)
class BodyCollapseSpan:
    """Byte range of an AST symbol body to replace with a compact '...' placeholder."""

    start_byte: int
    end_byte: int
    placeholder: str


def is_minified_source(source_bytes: bytes) -> bool:
    """Detect packed single-line or densely minified source bundles in linear time."""
    if not source_bytes or not source_bytes.strip():
        return False
    cleaned_bytes = source_bytes.removeprefix(UTF8_BOM_BYTES)
    lines = cleaned_bytes.splitlines()
    if not lines:
        return False
    total_bytes = len(cleaned_bytes)
    avg_line_bytes = total_bytes / len(lines)
    longest_line_bytes = max(len(line) for line in lines)
    if (
        longest_line_bytes >= MINIFIED_SINGLE_LINE_BYTES
        and avg_line_bytes >= MINIFIED_AVG_WITH_LONG_LINE_BYTES
    ):
        return True
    return total_bytes >= MINIFIED_MIN_TOTAL_BYTES and avg_line_bytes >= MINIFIED_FULL_AVG_BYTES


def merge_collapse_spans(
    spans: Sequence[BodyCollapseSpan],
    byte_limit: int,
) -> list[BodyCollapseSpan]:
    """Filter invalid byte spans and drop nested intervals inside outer collapsed bodies."""
    valid_spans = [span for span in spans if 0 <= span.start_byte < span.end_byte <= byte_limit]
    if not valid_spans:
        return []
    ordered_spans = sorted(valid_spans, key=lambda span: (span.start_byte, -span.end_byte))
    merged: list[BodyCollapseSpan] = [ordered_spans[0]]
    for candidate in ordered_spans[1:]:
        previous = merged[-1]
        if candidate.start_byte >= previous.end_byte:
            merged.append(candidate)
    return merged


def _compact_blank_runs(raw_text: str) -> str:
    compacted_lines: list[str] = []
    blank_streak = 0
    for line in raw_text.splitlines():
        trimmed_right = line.rstrip()
        if not trimmed_right:
            blank_streak += 1
            if blank_streak <= EXCESS_BLANK_LINE_RUN:
                compacted_lines.append("")
            continue
        blank_streak = 0
        compacted_lines.append(trimmed_right)
    return "\n".join(compacted_lines).strip()


def render_collapsed_skeleton(
    source_bytes: bytes,
    spans: Sequence[BodyCollapseSpan],
) -> str:
    """Stitch source bytes with merged '...' body replacements while stripping any UTF-8 BOM."""
    if not source_bytes:
        return ""
    bom_offset = len(UTF8_BOM_BYTES) if source_bytes.startswith(UTF8_BOM_BYTES) else 0
    merged_spans = merge_collapse_spans(spans, len(source_bytes))
    chunks: list[bytes] = []
    cursor = bom_offset
    for span in merged_spans:
        effective_start = max(cursor, span.start_byte)
        if effective_start >= span.end_byte:
            continue
        if effective_start > cursor:
            chunks.append(source_bytes[cursor:effective_start])
        chunks.append(span.placeholder.encode("utf-8"))
        cursor = span.end_byte
    if cursor < len(source_bytes):
        chunks.append(source_bytes[cursor:])
    stitched = b"".join(chunks).decode("utf-8", errors="replace")
    return _compact_blank_runs(stitched)


def build_minified_shield_text(
    source_bytes: bytes,
    line_count: int,
    comment_prefix: str = "//",
) -> str:
    """Build a safe, language-appropriate summary for minified or single-line bundles."""
    cleaned = source_bytes.removeprefix(UTF8_BOM_BYTES)
    preview = cleaned[:MINIFIED_PREVIEW_CHARS].decode("utf-8", errors="replace").strip()
    prefix = comment_prefix.strip() or "//"
    header = (
        f"{prefix} [Magallan minified-file shield] {len(cleaned)} bytes across {line_count} lines."
    )
    if not preview:
        return header
    return f"{header}\n{preview} ..."
