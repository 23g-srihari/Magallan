"""Tree-sitter AST node inspection helpers for symbol naming, spans, and docstrings."""

from tree_sitter import Node

from codepack.domain.contracts import SymbolKind
from codepack.domain.parsing import (
    AstBlockSpan,
    GrammarProfile,
    clean_comment_lines,
    strip_python_string_quotes,
)
from codepack.ports import TokenCounter

MAX_DECLARATOR_DEPTH = 6
MAX_COMMENT_LOOKBACK = 20
MAX_COMMENT_LINE_GAP = 1
ROW_TO_LINE_OFFSET = 1

MODULE_CONTAINER_TYPES = frozenset(
    {
        "module",
        "mod_item",
        "namespace",
        "namespace_definition",
        "namespace_declaration",
        "package",
        "package_declaration",
    }
)
IDENTIFIER_NODE_TYPES = frozenset(
    {
        "identifier",
        "type_identifier",
        "field_identifier",
        "property_identifier",
        "constant",
        "word",
        "simple_identifier",
        "name",
        "qualified_identifier",
        "scoped_identifier",
    }
)
BODY_FALLBACK_TYPES = frozenset(
    {
        "block",
        "statement_block",
        "compound_statement",
        "declaration_list",
        "class_body",
        "field_declaration_list",
        "suite",
    }
)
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
DECLARATOR_WRAPPER_TYPES = frozenset(
    {
        "function_declarator",
        "pointer_declarator",
        "reference_declarator",
        "parenthesized_declarator",
        "array_declarator",
        "attributed_declarator",
    }
)
PARENT_ASSIGNMENT_TYPES = frozenset({"variable_declarator", "pair", "assignment_expression"})


def slice_utf8(source_bytes: bytes, start_byte: int, end_byte: int) -> str:
    """Decode an exact UTF-8 byte slice safely."""
    return source_bytes[start_byte:end_byte].decode("utf-8", errors="replace")


def unwrap_decorated_node(ast_node: Node) -> Node:
    """Resolve decorated wrapper nodes to their underlying definition node."""
    if ast_node.type != "decorated_definition":
        return ast_node
    inner_def = ast_node.child_by_field_name("definition")
    if inner_def is not None:
        return inner_def
    for child in ast_node.named_children:
        if child.type != "decorator":
            return child
    return ast_node


def _classify_go_type_spec(type_spec_node: Node) -> SymbolKind:
    type_child = type_spec_node.child_by_field_name("type")
    if type_child is not None and type_child.type == "interface_type":
        return SymbolKind.INTERFACE
    if type_child is not None and type_child.type == "struct_type":
        return SymbolKind.STRUCT
    return SymbolKind.CLASS


def classify_symbol_kind(
    inner_node: Node,
    profile: GrammarProfile,
    scope_path: tuple[str, ...],
) -> SymbolKind | None:
    """Map an AST node deterministically to a canonical SymbolKind or None."""
    node_type = inner_node.type
    resolved_kind: SymbolKind | None = None
    if node_type == "type_spec":
        resolved_kind = _classify_go_type_spec(inner_node)
    elif node_type in profile.interface_nodes:
        resolved_kind = SymbolKind.INTERFACE
    elif node_type in profile.struct_nodes:
        resolved_kind = SymbolKind.STRUCT
    elif node_type in profile.enum_nodes:
        resolved_kind = SymbolKind.ENUM
    elif node_type in profile.function_nodes:
        resolved_kind = SymbolKind.METHOD if scope_path else SymbolKind.FUNCTION
    elif node_type in profile.container_nodes:
        resolved_kind = (
            SymbolKind.MODULE if node_type in MODULE_CONTAINER_TYPES else SymbolKind.CLASS
        )
    return resolved_kind


def _unwrap_declarator_leaf(candidate_node: Node, source_bytes: bytes) -> str:
    current = candidate_node
    for _ in range(MAX_DECLARATOR_DEPTH):
        if current.type not in DECLARATOR_WRAPPER_TYPES:
            break
        nested = current.child_by_field_name("declarator")
        if nested is None:
            break
        current = nested
    return slice_utf8(source_bytes, current.start_byte, current.end_byte).strip()


def extract_symbol_name(inner_node: Node, source_bytes: bytes, profile: GrammarProfile) -> str:
    """Extract the clean declared symbol identifier from an AST definition node."""
    for field_name in profile.name_fields:
        field_node = inner_node.child_by_field_name(field_name)
        if field_node is not None:
            resolved = _unwrap_declarator_leaf(field_node, source_bytes)
            if resolved:
                return resolved
    if inner_node.type == "impl_item":
        impl_type = inner_node.child_by_field_name("type")
        if impl_type is not None:
            return slice_utf8(source_bytes, impl_type.start_byte, impl_type.end_byte).strip()
    parent = inner_node.parent
    if (
        inner_node.type in {"arrow_function", "function_expression"}
        and parent is not None
        and parent.type in PARENT_ASSIGNMENT_TYPES
    ):
        for attr in ("name", "key", "left"):
            target = parent.child_by_field_name(attr)
            if target is not None:
                return slice_utf8(source_bytes, target.start_byte, target.end_byte).strip()
    for child in inner_node.named_children:
        if child.type in IDENTIFIER_NODE_TYPES:
            return slice_utf8(source_bytes, child.start_byte, child.end_byte).strip()
    return ""


def find_body_node(inner_node: Node, profile: GrammarProfile) -> Node | None:
    """Locate the AST body subtree node for a function, method, or container."""
    for field_name in profile.body_fields:
        body_node = inner_node.child_by_field_name(field_name)
        if body_node is not None:
            return body_node
    for child in inner_node.named_children:
        if child.type in BODY_FALLBACK_TYPES:
            return child
    return None


def _extract_python_body_docstring(body_node: Node | None, source_bytes: bytes) -> str:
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
    outer_node: Node,
    source_bytes: bytes,
    profile: GrammarProfile,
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
) -> str:
    """Extract a Python string docstring or contiguous leading doc comments."""
    if profile.profile_name == "python":
        py_doc = _extract_python_body_docstring(body_node, source_bytes)
        if py_doc:
            return py_doc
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
    while sibling is not None and steps < MAX_COMMENT_LOOKBACK:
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


def collect_inner_blocks(
    body_node: Node,
    source_bytes: bytes,
    token_counter: TokenCounter,
    symbol_max_tokens: int,
) -> list[AstBlockSpan]:
    """Collect measured AST statement/block spans inside an oversized function body."""
    raw_children = list(body_node.named_children)
    if len(raw_children) == 1 and raw_children[0].type in BODY_FALLBACK_TYPES:
        raw_children = list(raw_children[0].named_children)
    block_spans: list[AstBlockSpan] = []
    for stmt_node in raw_children:
        stmt_text = slice_utf8(source_bytes, stmt_node.start_byte, stmt_node.end_byte)
        if not stmt_text.strip():
            continue
        stmt_tokens = token_counter.count_tokens(stmt_text)
        start_line = stmt_node.start_point.row + ROW_TO_LINE_OFFSET
        end_line = max(start_line, stmt_node.end_point.row + ROW_TO_LINE_OFFSET)
        if (
            stmt_tokens > symbol_max_tokens
            and stmt_node.type in BODY_FALLBACK_TYPES
            and stmt_node.named_children
        ):
            block_spans.extend(
                collect_inner_blocks(stmt_node, source_bytes, token_counter, symbol_max_tokens)
            )
            continue
        block_spans.append(
            AstBlockSpan(
                start_byte=stmt_node.start_byte,
                end_byte=stmt_node.end_byte,
                start_line=start_line,
                end_line=end_line,
                token_count=stmt_tokens,
            )
        )
    return block_spans
