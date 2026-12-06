"""Base domain contract types, enums, and boundary validators for CodePack."""

import math
import re
import unicodedata
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import PurePosixPath, PureWindowsPath

from pydantic import BaseModel, ConfigDict

SHA256_HEX_LENGTH = 64
HEX_DIGITS = frozenset("0123456789abcdef")
MULTI_SLASH_PATTERN = re.compile(r"/+")


class SymbolKind(StrEnum):
    """Canonical AST symbol classifications across supported programming languages."""

    FUNCTION = "function"
    METHOD = "method"
    CLASS = "class"
    INTERFACE = "interface"
    STRUCT = "struct"
    ENUM = "enum"
    MODULE = "module"
    CONSTRUCTOR = "constructor"
    PROPERTY = "property"
    MACRO = "macro"
    TYPE_ALIAS = "type_alias"
    NAMESPACE = "namespace"
    SECTION = "section"
    HEADING = "heading"
    KEY = "key"
    TAG = "tag"
    RULE = "rule"
    VARIABLE = "variable"
    CONSTANT = "constant"


class EdgeKind(StrEnum):
    """Directed syntactic dependency relationships between symbols and files."""

    IMPORTS = "imports"
    CALLS = "calls"
    INHERITS = "inherits"
    IMPLEMENTS = "implements"
    EXPORTS = "exports"


class ResolutionStatus(StrEnum):
    """Resolution confidence category for syntactic dependency edge targets."""

    RESOLVED = "resolved"
    EXTERNAL = "external"
    AMBIGUOUS = "ambiguous"
    UNRESOLVED = "unresolved"


class IndexStatusReason(StrEnum):
    """Explicit reason code reporting index health state or self-healing rebuilds."""

    MISSING = "missing"
    HEALTHY = "healthy"
    CREATED_FRESH = "created_fresh"
    CORRUPT_DB = "corrupt_db"
    SCHEMA_MISMATCH = "schema_mismatch"
    RECOVERED_CORRUPT_DB = "recovered_corrupt_db"
    REBUILT_SCHEMA_MISMATCH = "rebuilt_schema_mismatch"


class CodePackContract(BaseModel):
    """Immutable base contract forbidding mutation and undeclared fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


def require_strict_int(raw_number: object, field_label: str, *, minimum: int = 0) -> int:
    """Validate an exact integer >= minimum while rejecting booleans and floats."""
    if isinstance(raw_number, bool) or not isinstance(raw_number, int) or raw_number < minimum:
        raise ValueError(f"{field_label} must be an integer >= {minimum}.")
    return raw_number


def require_non_blank(raw_text: object, field_label: str) -> str:
    """Validate string type, strip outer whitespace, and reject empty strings."""
    if not isinstance(raw_text, str):
        raise ValueError(f"{field_label} must be a string.")
    cleaned_text = raw_text.strip()
    if not cleaned_text:
        raise ValueError(f"{field_label} must not be blank.")
    return cleaned_text


def _validate_relative_raw_path(raw_path: object) -> str:
    if not isinstance(raw_path, str):
        raise ValueError("Repository path must be a string.")
    if "\x00" in raw_path:
        raise ValueError("Repository path must not contain NUL bytes.")
    trimmed = unicodedata.normalize("NFC", raw_path.strip())
    if not trimmed:
        raise ValueError("Repository path must not be blank.")
    if trimmed.endswith(("/", "\\")):
        raise ValueError(f"Repository path must point to a file, got: {raw_path!r}")
    if ":" in trimmed or PureWindowsPath(trimmed).is_absolute():
        raise ValueError(f"Repository path must be relative, got: {raw_path!r}")
    posix_candidate = MULTI_SLASH_PATTERN.sub("/", trimmed.replace("\\", "/"))
    if PurePosixPath(posix_candidate).is_absolute() or posix_candidate.startswith("/"):
        raise ValueError(f"Repository path must be relative, got: {raw_path!r}")
    return posix_candidate


def normalize_repo_path(raw_path: object) -> str:
    """Normalize a repository-relative path to NFC POSIX form and reject unsafe paths."""
    posix_candidate = _validate_relative_raw_path(raw_path)
    filtered_parts: list[str] = []
    for segment in PurePosixPath(posix_candidate).parts:
        if segment == "..":
            raise ValueError(f"Repository path must not escape workspace: {raw_path!r}")
        if segment not in {"", "."}:
            filtered_parts.append(segment)
    if not filtered_parts:
        raise ValueError(f"Repository path must point to a file, got: {raw_path!r}")
    return "/".join(filtered_parts)


def canonical_repo_path(raw_path: str) -> str:
    """Return case-folded NFC POSIX key for case-insensitive filesystem lookups."""
    return normalize_repo_path(raw_path).casefold()


def require_sha256_hex(raw_digest: object) -> str:
    """Validate and lowercase a 64-character SHA-256 hex digest."""
    if not isinstance(raw_digest, str):
        raise ValueError("Digest must be a string.")
    normalized_digest = raw_digest.strip().lower()
    if len(normalized_digest) != SHA256_HEX_LENGTH or not set(normalized_digest) <= HEX_DIGITS:
        raise ValueError("Digest must be a 64-character SHA-256 hexadecimal string.")
    return normalized_digest


def require_utc_datetime(raw_timestamp: object) -> datetime:
    """Reject naive datetimes and normalize timezone-aware timestamps to UTC."""
    if not isinstance(raw_timestamp, datetime):
        raise ValueError("Timestamp must be a datetime instance.")
    if raw_timestamp.tzinfo is None or raw_timestamp.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware.")
    return raw_timestamp.astimezone(UTC)


def require_finite_score(raw_score: object) -> float:
    """Reject booleans, non-numeric values, and NaN or infinite scores."""
    if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
        raise ValueError("Score must be a finite numeric value.")
    numeric_score = float(raw_score)
    if not math.isfinite(numeric_score):
        raise ValueError("Score must be finite.")
    return numeric_score
