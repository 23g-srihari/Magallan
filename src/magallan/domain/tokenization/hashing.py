"""Line-shift-proof SHA-256 content hashing for symbols and source files."""

import hashlib

HASH_ENCODING = "utf-8"
MULTILINE_DELIMITERS = ('"""', "'''", "`")


def _advance_multiline_delimiter(line_text: str, active_delimiter: str | None) -> str | None:
    cursor = 0
    while cursor < len(line_text):
        if line_text[cursor] == "\\":
            cursor += 2
            continue
        if active_delimiter is not None:
            if line_text.startswith(active_delimiter, cursor):
                cursor += len(active_delimiter)
                active_delimiter = None
                continue
            cursor += 1
            continue
        matched = next(
            (delim for delim in MULTILINE_DELIMITERS if line_text.startswith(delim, cursor)),
            None,
        )
        if matched is not None:
            active_delimiter = matched
            cursor += len(matched)
            continue
        cursor += 1
    return active_delimiter


def normalize_code_block(raw_code: str) -> str:
    """Normalize newlines and outer blanks, keeping indent and literal trailing spaces."""
    unified = raw_code.replace("\r\n", "\n").replace("\r", "\n")
    normalized_lines: list[str] = []
    active_delimiter: str | None = None
    for line_text in unified.split("\n"):
        was_in_literal = active_delimiter is not None
        active_delimiter = _advance_multiline_delimiter(line_text, active_delimiter)
        stays_in_literal = was_in_literal or active_delimiter is not None
        normalized_lines.append(line_text if stays_in_literal else line_text.rstrip())
    first_non_empty = 0
    while first_non_empty < len(normalized_lines) and not normalized_lines[first_non_empty]:
        first_non_empty += 1
    last_non_empty = len(normalized_lines)
    while last_non_empty > first_non_empty and not normalized_lines[last_non_empty - 1]:
        last_non_empty -= 1
    return "\n".join(normalized_lines[first_non_empty:last_non_empty])


def _update_length_prefixed(hasher: "hashlib._Hash", field_text: str) -> None:
    encoded = field_text.encode(HASH_ENCODING)
    hasher.update(f"{len(encoded)}:".encode("ascii"))
    hasher.update(encoded)


def compute_symbol_hash(qualified_name: str, signature: str, body: str) -> str:
    """Compute a line-number-independent SHA-256 digest for one AST symbol."""
    hasher = hashlib.sha256()
    _update_length_prefixed(hasher, qualified_name.strip())
    _update_length_prefixed(hasher, normalize_code_block(signature))
    _update_length_prefixed(hasher, normalize_code_block(body))
    return hasher.hexdigest()


def compute_file_hash(raw_bytes: bytes) -> str:
    """Compute the SHA-256 hex digest of raw file bytes."""
    return hashlib.sha256(raw_bytes).hexdigest()
