"""Tree-sitter AST node inspection helpers for symbol classification, naming, and spans."""

from tree_sitter import Node

from codepack.adapters.parsing.ast_docstrings import (
    BLOCK_CONTAINER_TYPES,
    ROW_TO_LINE_OFFSET,
    collect_inner_blocks,
    extract_docstring,
    node_visit_key,
    slice_utf8,
)
from codepack.adapters.parsing.ast_node_sets import (
    BODY_WRAPPER_TYPES,
    DECLARATOR_WRAPPER_TYPES,
    IDENTIFIER_NODE_TYPES,
    MODULE_CONTAINER_TYPES,
    NESTED_NAME_WRAPPERS,
    NON_NAME_FIELD_NAMES,
    PARENT_ASSIGNMENT_TYPES,
)
from codepack.adapters.parsing.ast_scopes import (
    extract_receiver_scope,
    extract_transparent_scope,
    extract_uppercase_constant_name,
)
from codepack.domain.contracts import SymbolKind
from codepack.domain.parsing import GrammarProfile, strip_wrapping_quotes

MIN_SEXP_CHILDREN = 2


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


def _classify_call_keyword_symbol(
    inner_node: Node, profile: GrammarProfile, in_class_scope: bool, source_bytes: bytes
) -> SymbolKind | None:
    if not (profile.call_def_keywords or profile.call_container_keywords):
        return None
    target = inner_node.child_by_field_name("target")
    if target is None:
        return None
    keyword = slice_utf8(source_bytes, target.start_byte, target.end_byte).strip()
    if keyword in profile.call_container_keywords:
        return SymbolKind.CLASS
    if keyword in profile.call_def_keywords:
        return SymbolKind.METHOD if in_class_scope else SymbolKind.FUNCTION
    return None


def _classify_sexp_keyword_symbol(
    inner_node: Node, profile: GrammarProfile, in_class_scope: bool, source_bytes: bytes
) -> SymbolKind | None:
    if not (profile.sexp_def_keywords or profile.sexp_container_keywords):
        return None
    if not inner_node.named_children:
        return None
    keyword = slice_utf8(
        source_bytes, inner_node.named_children[0].start_byte, inner_node.named_children[0].end_byte
    ).strip()
    if keyword in profile.sexp_container_keywords:
        return SymbolKind.MODULE
    if keyword in profile.sexp_def_keywords:
        return SymbolKind.METHOD if in_class_scope else SymbolKind.FUNCTION
    return None


def _classify_declared_node_type(
    inner_node: Node,
    profile: GrammarProfile,
    in_class_scope: bool,
    source_bytes: bytes,
    scope_depth: int,
) -> SymbolKind | None:
    node_type = inner_node.type
    if node_type == "type_spec" and node_type in profile.container_nodes:
        return _classify_go_type_spec(inner_node)
    has_receiver = inner_node.child_by_field_name("receiver") is not None
    function_kind = SymbolKind.METHOD if (in_class_scope or has_receiver) else SymbolKind.FUNCTION
    container_kind = SymbolKind.MODULE if node_type in MODULE_CONTAINER_TYPES else SymbolKind.CLASS
    kind_table = (
        (profile.interface_nodes, SymbolKind.INTERFACE),
        (profile.struct_nodes, SymbolKind.STRUCT),
        (profile.enum_nodes, SymbolKind.ENUM),
        (profile.heading_nodes, SymbolKind.HEADING),
        (profile.rule_nodes, SymbolKind.RULE),
        (profile.section_nodes, SymbolKind.SECTION),
        (profile.key_nodes, SymbolKind.KEY),
        (profile.function_nodes, function_kind),
        (profile.container_nodes, container_kind),
    )
    for node_set, symbol_kind in kind_table:
        if node_type in node_set:
            return symbol_kind
    if node_type in profile.constant_nodes and (scope_depth == 0 or in_class_scope):
        return SymbolKind.CONSTANT
    if (
        scope_depth == 0
        and node_type in profile.uppercase_constant_nodes
        and extract_uppercase_constant_name(inner_node, source_bytes)
    ):
        return SymbolKind.CONSTANT
    return None


def classify_symbol_kind(
    inner_node: Node,
    profile: GrammarProfile,
    in_class_scope: bool = False,
    source_bytes: bytes = b"",
    scope_depth: int = 0,
) -> SymbolKind | None:
    """Map an AST node deterministically to a canonical SymbolKind or None."""
    declared = _classify_declared_node_type(
        inner_node, profile, in_class_scope, source_bytes, scope_depth
    )
    if declared is not None:
        return declared
    if source_bytes and inner_node.type == "call":
        return _classify_call_keyword_symbol(inner_node, profile, in_class_scope, source_bytes)
    if source_bytes and inner_node.type in {"list", "list_lit"}:
        return _classify_sexp_keyword_symbol(inner_node, profile, in_class_scope, source_bytes)
    return None


def _next_declarator_child(node: Node) -> Node | None:
    nested = node.child_by_field_name("declarator")
    if nested is not None:
        return nested
    if node.type == "parenthesized_declarator":
        for child in node.named_children:
            if child.type in DECLARATOR_WRAPPER_TYPES or child.type in IDENTIFIER_NODE_TYPES:
                return child
    return None


def _unwrap_declarator_leaf(candidate_node: Node, source_bytes: bytes) -> str:
    current = candidate_node
    seen_nodes: set[object] = set()
    while current.type in DECLARATOR_WRAPPER_TYPES:
        node_key = node_visit_key(current)
        if node_key in seen_nodes:
            break
        seen_nodes.add(node_key)
        nested = _next_declarator_child(current)
        if nested is None:
            break
        current = nested
    return slice_utf8(source_bytes, current.start_byte, current.end_byte).strip()


def _extract_keyword_form_name(inner_node: Node, source_bytes: bytes) -> str:
    if inner_node.type == "call":
        for child in inner_node.named_children:
            if child.type == "arguments" and child.named_children:
                first_arg = child.named_children[0]
                nested_target = first_arg.child_by_field_name("target")
                leaf = nested_target if nested_target is not None else first_arg
                return slice_utf8(source_bytes, leaf.start_byte, leaf.end_byte).strip()
    if (
        inner_node.type in {"list", "list_lit"}
        and len(inner_node.named_children) >= MIN_SEXP_CHILDREN
    ):
        name_node = inner_node.named_children[1]
        if name_node.type in {"list", "list_lit"} and name_node.named_children:
            name_node = name_node.named_children[0]
        return slice_utf8(source_bytes, name_node.start_byte, name_node.end_byte).strip()
    return ""


def _find_named_field_text(inner_node: Node, source_bytes: bytes, profile: GrammarProfile) -> str:
    for field_name in profile.name_fields:
        field_node = inner_node.child_by_field_name(field_name)
        if field_node is not None:
            resolved = _unwrap_declarator_leaf(field_node, source_bytes)
            if inner_node.type in profile.key_nodes:
                resolved = strip_wrapping_quotes(resolved)
            if resolved:
                return resolved
    return ""


def _collect_name_candidates(inner_node: Node, profile: GrammarProfile) -> list[Node]:
    body_nodes = {
        candidate
        for body_field in profile.body_fields
        if (candidate := inner_node.child_by_field_name(body_field)) is not None
    }
    return [
        child
        for idx, child in enumerate(inner_node.named_children)
        if child not in body_nodes
        and inner_node.field_name_for_named_child(idx) not in NON_NAME_FIELD_NAMES
    ]


def _find_direct_or_nested_name(
    inner_node: Node, source_bytes: bytes, profile: GrammarProfile
) -> str:
    stack: list[Node] = [inner_node]
    seen_nodes: set[object] = set()
    while stack:
        current = stack.pop()
        if current.type in IDENTIFIER_NODE_TYPES:
            text = slice_utf8(source_bytes, current.start_byte, current.end_byte).strip()
            if text:
                return text
            continue
        node_key = node_visit_key(current)
        if node_key in seen_nodes:
            continue
        seen_nodes.add(node_key)
        field_text = _find_named_field_text(current, source_bytes, profile)
        if field_text:
            return field_text
        candidates = _collect_name_candidates(current, profile)
        id_leaves = [child for child in candidates if child.type in IDENTIFIER_NODE_TYPES]
        wrappers = [child for child in candidates if child.type in NESTED_NAME_WRAPPERS]
        stack.extend(reversed(wrappers))
        stack.extend(reversed(id_leaves))
    return ""


def _extract_parent_assignment_name(
    inner_node: Node, source_bytes: bytes, profile: GrammarProfile
) -> str:
    parent = inner_node.parent
    if parent is None or parent.type not in PARENT_ASSIGNMENT_TYPES:
        return ""
    for attr in ("name", "property", "key", "left"):
        target = parent.child_by_field_name(attr)
        if target is not None:
            return slice_utf8(source_bytes, target.start_byte, target.end_byte).strip()
    for sibling in parent.named_children:
        if sibling == inner_node:
            continue
        if sibling.type in NESTED_NAME_WRAPPERS:
            nested = _find_direct_or_nested_name(sibling, source_bytes, profile)
            if nested:
                return nested
        if sibling.type in IDENTIFIER_NODE_TYPES:
            return slice_utf8(source_bytes, sibling.start_byte, sibling.end_byte).strip()
    return ""


def extract_symbol_name(inner_node: Node, source_bytes: bytes, profile: GrammarProfile) -> str:
    """Extract the clean declared symbol identifier from an AST definition node."""
    is_keyword_call = inner_node.type == "call" and (
        profile.call_def_keywords or profile.call_container_keywords
    )
    is_keyword_sexp = inner_node.type in {"list", "list_lit"} and (
        profile.sexp_def_keywords or profile.sexp_container_keywords
    )
    if is_keyword_call or is_keyword_sexp:
        return _extract_keyword_form_name(inner_node, source_bytes)
    if inner_node.type in profile.uppercase_constant_nodes:
        const_name = extract_uppercase_constant_name(inner_node, source_bytes)
        if const_name:
            return const_name
    direct_name = _find_direct_or_nested_name(inner_node, source_bytes, profile)
    if direct_name:
        return direct_name
    return _extract_parent_assignment_name(inner_node, source_bytes, profile)


def _direct_body_child(node: Node, profile: GrammarProfile) -> Node | None:
    for field_name in profile.body_fields:
        body_node = node.child_by_field_name(field_name)
        if body_node is not None:
            return body_node
    for child in node.named_children:
        if child.type in BLOCK_CONTAINER_TYPES or child.type == "let_binding":
            return child
    sibling = node.next_named_sibling
    if sibling is not None and sibling.type in profile.sibling_body_nodes:
        return sibling
    return None


def find_body_node(inner_node: Node, profile: GrammarProfile) -> Node | None:
    """Iteratively locate the AST body subtree node for a function, method, or container."""
    current = _direct_body_child(inner_node, profile)
    seen_nodes: set[object] = set()
    while current is not None and current.type in BODY_WRAPPER_TYPES:
        node_key = node_visit_key(current)
        if node_key in seen_nodes:
            break
        seen_nodes.add(node_key)
        nested = _direct_body_child(current, profile)
        if nested is None:
            break
        current = nested
    return current


__all__ = [
    "ROW_TO_LINE_OFFSET",
    "classify_symbol_kind",
    "collect_inner_blocks",
    "extract_docstring",
    "extract_receiver_scope",
    "extract_symbol_name",
    "extract_transparent_scope",
    "find_body_node",
    "slice_utf8",
    "unwrap_decorated_node",
]
