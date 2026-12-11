"""Pure syntactic dependency normalization, relative-path resolution, and edge deduplication."""

from collections.abc import Sequence
from pathlib import PurePosixPath

from magallan.domain.contracts import DependencyEdge, EdgeKind, normalize_repo_path
from magallan.domain.parsing.profile_models import DEFAULT_SELF_RECEIVERS

MODULE_SCOPE_NAME = "<module>"
MIN_QUOTED_LENGTH = 2
MAX_CALLEE_CHARS = 120
DISALLOWED_CALLEE_CHARS = frozenset(" \t\r\n(){}=;")


def strip_wrapping_quotes(raw_text: str) -> str:
    """Strip surrounding quotes or angle brackets from an import specifier."""
    trimmed = raw_text.strip()
    if len(trimmed) < MIN_QUOTED_LENGTH:
        return trimmed
    for opener, closer in (('"', '"'), ("'", "'"), ("`", "`"), ("<", ">")):
        if trimmed.startswith(opener) and trimmed.endswith(closer):
            return trimmed[1:-1].strip()
    return trimmed


def normalize_callee_target(
    raw_callee: str,
    class_scope: str = "",
    receiver_prefixes: tuple[str, ...] = DEFAULT_SELF_RECEIVERS,
) -> str:
    """Normalize a syntactic callee expression and resolve receiver calls to class scope."""
    cleaned = raw_callee.strip()
    if not cleaned or len(cleaned) > MAX_CALLEE_CHARS:
        return ""
    if any(ch in DISALLOWED_CALLEE_CHARS for ch in cleaned):
        return ""
    for prefix in receiver_prefixes:
        if cleaned.startswith(prefix):
            member_part = cleaned[len(prefix) :].strip(".")
            if not member_part:
                return ""
            return f"{class_scope}.{member_part}" if class_scope else member_part
    return cleaned


def _resolve_dotted_relative(
    base_parts: list[str],
    spec_text: str,
    default_extension: str,
) -> str | None:
    dot_count = 0
    while dot_count < len(spec_text) and spec_text[dot_count] == ".":
        dot_count += 1
    up_steps = dot_count - 1
    if up_steps > len(base_parts):
        return None
    target_parts = list(base_parts[: len(base_parts) - up_steps])
    dotted_remainder = spec_text[dot_count:].strip(".")
    if not dotted_remainder:
        return None
    module_segments = [part for part in dotted_remainder.split(".") if part]
    if not module_segments:
        return None
    target_parts.extend(module_segments)
    candidate = f"{'/'.join(target_parts)}{default_extension}"
    try:
        return normalize_repo_path(candidate)
    except ValueError:
        return None


def _resolve_posix_relative(
    base_parts: list[str],
    spec_text: str,
    default_extension: str = "",
) -> str | None:
    if spec_text.endswith("/"):
        return None
    resolved_parts = list(base_parts)
    has_named_target = False
    for segment in spec_text.split("/"):
        if not segment or segment == ".":
            has_named_target = False
            continue
        if segment == "..":
            if not resolved_parts:
                return None
            resolved_parts.pop()
            has_named_target = False
            continue
        resolved_parts.append(segment)
        has_named_target = True
    if not resolved_parts or not has_named_target:
        return None
    if default_extension and "." not in resolved_parts[-1]:
        resolved_parts[-1] = f"{resolved_parts[-1]}{default_extension}"
    try:
        return normalize_repo_path("/".join(resolved_parts))
    except ValueError:
        return None


def resolve_relative_target_file(
    source_file: str,
    import_spec: str,
    *,
    is_quoted: bool = False,
    default_extension: str = "",
    supports_quoted_local_include: bool = False,
) -> str | None:
    """Resolve a repo-relative import string to a safe repo path, or None if external/unsafe."""
    try:
        clean_source = normalize_repo_path(source_file)
    except ValueError:
        return None
    parent_parts = [
        part for part in PurePosixPath(clean_source).parent.parts if part not in {"", "."}
    ]
    spec_text = strip_wrapping_quotes(import_spec).replace("\\", "/")
    if not spec_text:
        return None
    if spec_text.startswith(".") and not spec_text.startswith(("./", "../")):
        return _resolve_dotted_relative(parent_parts, spec_text, default_extension)
    if spec_text.startswith(("./", "../")):
        return _resolve_posix_relative(parent_parts, spec_text, default_extension)
    if is_quoted and supports_quoted_local_include and " " not in spec_text:
        return _resolve_posix_relative(parent_parts, spec_text)
    return None


def build_edge_dedup_key(edge: DependencyEdge) -> tuple[str, str, str | None, EdgeKind]:
    """Build the canonical deduplication key preserving source, target, file, and edge kind."""
    return (edge.source_symbol, edge.target_name, edge.target_file, edge.kind)


def deduplicate_edges(raw_edges: Sequence[DependencyEdge]) -> tuple[DependencyEdge, ...]:
    """Deduplicate edges in first-seen order so earliest source line numbers are preserved."""
    seen_keys: set[tuple[str, str, str | None, EdgeKind]] = set()
    unique_edges: list[DependencyEdge] = []
    for candidate_edge in raw_edges:
        dedup_key = build_edge_dedup_key(candidate_edge)
        if dedup_key not in seen_keys:
            seen_keys.add(dedup_key)
            unique_edges.append(candidate_edge)
    return tuple(unique_edges)
