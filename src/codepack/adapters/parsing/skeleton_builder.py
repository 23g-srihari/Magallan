"""Tree-sitter file skeleton builder collapsing function bodies to '...' cleanly."""

from tree_sitter import Node, Tree

from codepack.adapters.parsing.ast_helpers import find_body_node, unwrap_decorated_node
from codepack.config import CodePackSettings
from codepack.domain.parsing import (
    BodyCollapseSpan,
    LanguageSpec,
    build_minified_shield_text,
    is_minified_source,
    render_collapsed_skeleton,
)
from codepack.ports import TokenCounter

SKELETON_TRUNCATED_SUFFIX = "\n... (truncated)"
WHITESPACE_BYTES = frozenset(b" \t\r\n")


def _build_body_collapse_span(
    body_node: Node,
    inner_node: Node,
    source_bytes: bytes,
    profile_name: str,
) -> BodyCollapseSpan:
    body_start = body_node.start_byte
    body_end = body_node.end_byte
    if source_bytes[body_start : body_start + 1] == b"{":
        return BodyCollapseSpan(body_start, body_end, "{ ... }")
    if profile_name == "python":
        cursor = body_start
        while cursor > inner_node.start_byte and source_bytes[cursor - 1] in WHITESPACE_BYTES:
            cursor -= 1
        if cursor > inner_node.start_byte and source_bytes[cursor - 1 : cursor] == b":":
            return BodyCollapseSpan(cursor, body_end, " ...")
    return BodyCollapseSpan(body_start, body_end, "...")


def collect_collapse_spans(
    tree: Tree,
    source_bytes: bytes,
    spec: LanguageSpec,
) -> list[BodyCollapseSpan]:
    """Collect valid function and method body byte ranges for '...' collapsing."""
    if not spec.profile.collapse_bodies or not source_bytes:
        return []
    spans: list[BodyCollapseSpan] = []
    stack: list[Node] = [tree.root_node]
    while stack:
        current = stack.pop()
        if current is tree.root_node:
            stack.extend(reversed(current.named_children))
            continue
        inner_node = unwrap_decorated_node(current)
        if (
            inner_node.type in spec.profile.function_nodes
            and not current.has_error
            and not inner_node.has_error
        ):
            body_node = find_body_node(inner_node, spec.profile)
            if (
                body_node is not None
                and not body_node.is_missing
                and not body_node.has_error
                and body_node.end_byte > body_node.start_byte
            ):
                spans.append(
                    _build_body_collapse_span(
                        body_node,
                        inner_node,
                        source_bytes,
                        spec.profile.profile_name,
                    )
                )
                continue
        stack.extend(reversed(current.named_children))
    return spans


def _cap_skeleton_tokens(
    skeleton_text: str,
    token_counter: TokenCounter,
    max_skeleton_tokens: int,
) -> tuple[str, int]:
    if not skeleton_text:
        return "", 0
    measured_tokens = token_counter.count_tokens(skeleton_text)
    if measured_tokens <= max_skeleton_tokens:
        return skeleton_text, measured_tokens
    suffix_tokens = token_counter.count_tokens(SKELETON_TRUNCATED_SUFFIX)
    body_budget = max(0, max_skeleton_tokens - suffix_tokens)
    trimmed_body = token_counter.truncate_to_tokens(skeleton_text, body_budget).rstrip()
    capped_text = f"{trimmed_body}{SKELETON_TRUNCATED_SUFFIX}".strip()
    if token_counter.count_tokens(capped_text) > max_skeleton_tokens:
        capped_text = token_counter.truncate_to_tokens(capped_text, max_skeleton_tokens).rstrip()
    return capped_text, token_counter.count_tokens(capped_text)


def render_tree_skeleton(
    tree: Tree,
    source_bytes: bytes,
    spec: LanguageSpec,
    settings: CodePackSettings,
    token_counter: TokenCounter,
) -> tuple[str, int, int]:
    """Render token-capped '...' skeleton text, token count, and line count."""
    line_count = len(source_bytes.splitlines())
    if not source_bytes or not source_bytes.strip():
        return "", 0, line_count
    if is_minified_source(source_bytes):
        raw_skeleton = build_minified_shield_text(source_bytes, line_count)
    else:
        collapse_spans = collect_collapse_spans(tree, source_bytes, spec)
        raw_skeleton = render_collapsed_skeleton(source_bytes, collapse_spans)
    capped_text, token_count = _cap_skeleton_tokens(
        raw_skeleton, token_counter, settings.skeleton_max_tokens
    )
    return capped_text, token_count, line_count
