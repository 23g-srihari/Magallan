"""Line-shift-proof SHA-256 content hashing for symbols and source files."""

import hashlib

HASH_ENCODING = "utf-8"


def normalize_code_block(raw_code: str) -> str:
    """Normalize line endings and trailing spaces while preserving leading indentation."""
    unified = raw_code.replace("\r\n", "\n").replace("\r", "\n")
    stripped_lines = [line.rstrip() for line in unified.split("\n")]
    first_non_empty = 0
    while first_non_empty < len(stripped_lines) and not stripped_lines[first_non_empty]:
        first_non_empty += 1
    last_non_empty = len(stripped_lines)
    while last_non_empty > first_non_empty and not stripped_lines[last_non_empty - 1]:
        last_non_empty -= 1
    return "\n".join(stripped_lines[first_non_empty:last_non_empty])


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
