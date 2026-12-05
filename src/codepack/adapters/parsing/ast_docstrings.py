"""Tree-sitter AST docstring extraction and iterative function block collectors."""

from tree_sitter import Node

from codepack.domain.parsing import (
    AstBlockSpan,
    GrammarProfile,
    clean_comment_lines,
    strip_python_string_quotes,
)
from codepack.ports import TokenCounter

MAX_COMMENT_LOOKBACK = 200
MAX_COMMENT_LINE_GAP = 1
ROW_TO_LINE_OFFSET = 1
COMMENT_NODE_TYPES = frozenset(
    {
        "comment",
        "line_comment",
        "block_comment",
        "doc_comment",
        "line_outer_doc_comment",
        "block_outer_doc_comment",
    }
)
COMMENT_WRAPPER_PARENTS = frozenset(
    {"export_statement", "export_declaration", "decorated_definition"}
)
BLOCK_CONTAINER_TYPES = frozenset(
    {
        "block",
        "statement_block",
        "compound_statement",
        "declaration_list",
        "class_body",
        "field_declaration_list",
        "suite",
        "body_statement",
        "do_block",
        "clause_body",
        "function_body",
        "aggregate_body",
        "contract_body",
        "template_body",
        "block_statement",
        "instr_list",
        "recipe_body",
        "handled_sequence_of_statements",
        "procedure",
        "body",
        "structure",
        "script_block",
        "function_clause",
        "module_field_func",
        "rule_body",
    }
)


def node_visit_key(ast_node: Node) -> object:
    """Return a cycle-safe unique identity key for a Tree-sitter node."""
    return getattr(ast_node, "id", (ast_node.start_byte, ast_node.end_byte, ast_node.type))


def slice_utf8(source_bytes: bytes, start_byte: int, end_byte: int) -> str:
    """Decode an exact UTF-8 byte slice safely."""
    return source_bytes[start_byte:end_byte].decode("utf-8", errors="replace")


def _extract_body_docstring(body_node: Node | None, source_bytes: bytes) -> str:
    if body_node is None or not body_node.named_children:
        return ""
    first_stmt = body_node.named_children[0]
    if first_stmt.type in {"docstring", "string"}:
        raw_literal = slice_utf8(source_bytes, first_stmt.start_byte, first_stmt.end_byte)
        return strip_python_string_quotes(raw_literal)
    if first_stmt.type == "expression_statement" and first_stmt.named_children:
        first_expr = first_stmt.named_children[0]
        if first_expr.type in {"docstring", "string"}:
            raw_literal = slice_utf8(source_bytes, first_expr.start_byte, first_expr.end_byte)
            return strip_python_string_quotes(raw_literal)
    return ""


def _extract_embedded_doc_comments(
    outer_node: Node, source_bytes: bytes, profile: GrammarProfile
) -> str:
    if not outer_node.named_children:
        return ""
    first_child = outer_node.named_children[0]
    if first_child.type != "attributes":
        return ""
    doc_lines = [
        slice_utf8(source_bytes, attr.start_byte, attr.end_byte)
        for attr in first_child.named_children
        if attr.type in COMMENT_NODE_TYPES
    ]
    return clean_comment_lines(doc_lines, profile.comment_prefixes) if doc_lines else ""


def extract_docstring(
    outer_node: Node,
    body_node: Node | None,
    source_bytes: bytes,
    profile: GrammarProfile,
    max_lookback: int = MAX_COMMENT_LOOKBACK,
) -> str:
    """Extract an in-body string docstring or contiguous leading doc comments."""
    if profile.body_docstring:
        body_doc = _extract_body_docstring(body_node, source_bytes)
        if body_doc:
            return body_doc
    embedded_doc = _extract_embedded_doc_comments(outer_node, source_bytes, profile)
    if embedded_doc:
        return embedded_doc
    anchor_node = outer_node
    while (
        anchor_node.prev_named_sibling is None
        and anchor_node.parent is not None
        and anchor_node.parent.type in COMMENT_WRAPPER_PARENTS
    ):
        anchor_node = anchor_node.parent
    comment_lines: list[str] = []
    anchor_row = anchor_node.start_point.row
    sibling = anchor_node.prev_named_sibling
    steps = 0
    while sibling is not None and steps < max_lookback:
        steps += 1
        if sibling.type not in COMMENT_NODE_TYPES:
            break
        if sibling.end_point.row + MAX_COMMENT_LINE_GAP < anchor_row:
            break
        comment_lines.append(slice_utf8(source_bytes, sibling.start_byte, sibling.end_byte))
        anchor_row = sibling.start_point.row
        sibling = sibling.prev_named_sibling
    if not comment_lines:
        return ""
    comment_lines.reverse()
    return clean_comment_lines(comment_lines, profile.comment_prefixes)


def _split_oversized_node_by_lines(
    stmt_node: Node,
    source_bytes: bytes,
    token_counter: TokenCounter,
    max_tokens: int,
) -> list[AstBlockSpan]:
    raw_lines = source_bytes[stmt_node.start_byte : stmt_node.end_byte].splitlines(keepends=True)
    if len(raw_lines) <= 1:
        return _split_single_long_span(stmt_node, source_bytes, token_counter, max_tokens)
    line_spans: list[AstBlockSpan] = []
    byte_cursor = stmt_node.start_byte
    line_cursor = stmt_node.start_point.row + ROW_TO_LINE_OFFSET
    for line_bytes in raw_lines:
        line_end = byte_cursor + len(line_bytes)
        line_text = line_bytes.decode("utf-8", errors="replace")
        if line_text.strip():
            tokens = token_counter.count_tokens(line_text)
            line_spans.append(AstBlockSpan(byte_cursor, line_end, line_cursor, line_cursor, tokens))
        byte_cursor = line_end
        line_cursor += 1
    return line_spans


def _split_single_long_span(
    stmt_node: Node,
    source_bytes: bytes,
    token_counter: TokenCounter,
    max_tokens: int,
) -> list[AstBlockSpan]:
    spans: list[AstBlockSpan] = []
    start_line = stmt_node.start_point.row + ROW_TO_LINE_OFFSET
    end_line = max(start_line, stmt_node.end_point.row + ROW_TO_LINE_OFFSET)
    cursor = stmt_node.start_byte
    while cursor < stmt_node.end_byte:
        remaining_text = slice_utf8(source_bytes, cursor, stmt_node.end_byte)
        piece = token_counter.truncate_to_tokens(remaining_text, max_tokens)
        if not piece:
            break
        piece_bytes = len(piece.encode("utf-8"))
        next_cursor = min(stmt_node.end_byte, cursor + max(1, piece_bytes))
        spans.append(
            AstBlockSpan(
                cursor, next_cursor, start_line, end_line, token_counter.count_tokens(piece)
            )
        )
        cursor = next_cursor
    return spans


def _unwrap_single_block_children(body_node: Node) -> list[Node]:
    children = list(body_node.named_children)
    seen_nodes: set[object] = set()
    while len(children) == 1 and children[0].type in BLOCK_CONTAINER_TYPES:
        wrapper = children[0]
        node_key = node_visit_key(wrapper)
        if node_key in seen_nodes or not wrapper.named_children:
            break
        seen_nodes.add(node_key)
        children = list(wrapper.named_children)
    return children


def _has_nested_block_children(stmt_node: Node) -> bool:
    if stmt_node.type in BLOCK_CONTAINER_TYPES and stmt_node.named_children:
        return True
    return any(
        child.type in BLOCK_CONTAINER_TYPES and child.named_children
        for child in stmt_node.named_children
    )


def collect_inner_blocks(
    body_node: Node,
    source_bytes: bytes,
    token_counter: TokenCounter,
    symbol_max_tokens: int,
) -> list[AstBlockSpan]:
    """Iteratively collect bounded AST statement/block spans inside a giant function."""
    block_spans: list[AstBlockSpan] = []
    work_stack: list[Node] = list(reversed(_unwrap_single_block_children(body_node)))
    seen_nodes: set[object] = set()
    while work_stack:
        stmt_node = work_stack.pop()
        node_key = node_visit_key(stmt_node)
        if node_key in seen_nodes:
            continue
        seen_nodes.add(node_key)
        stmt_text = slice_utf8(source_bytes, stmt_node.start_byte, stmt_node.end_byte)
        if not stmt_text.strip():
            continue
        stmt_tokens = token_counter.count_tokens(stmt_text)
        start_line = stmt_node.start_point.row + ROW_TO_LINE_OFFSET
        end_line = max(start_line, stmt_node.end_point.row + ROW_TO_LINE_OFFSET)
        if stmt_tokens <= symbol_max_tokens:
            block_spans.append(
                AstBlockSpan(
                    stmt_node.start_byte, stmt_node.end_byte, start_line, end_line, stmt_tokens
                )
            )
            continue
        if _has_nested_block_children(stmt_node):
            work_stack.extend(reversed(stmt_node.named_children))
            continue
        block_spans.extend(
            _split_oversized_node_by_lines(
                stmt_node, source_bytes, token_counter, symbol_max_tokens
            )
        )
    return block_spans
