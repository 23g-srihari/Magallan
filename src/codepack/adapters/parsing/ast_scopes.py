"""AST scope, receiver, transparent-container, and constant classification helpers."""

import re

from tree_sitter import Node

from codepack.adapters.parsing.ast_docstrings import slice_utf8
from codepack.domain.parsing import GrammarProfile

UPPERCASE_CONSTANT_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]*$")
SKIP_CONSTANT_VALUE_TYPES = frozenset({"arrow_function", "function_expression"})
RECEIVER_TYPE_NODES = frozenset({"type_identifier", "identifier", "qualified_type"})


def strip_generic_type_args(raw_type: str) -> str:
    """Strip generic type argument brackets from an implemented or receiver type name."""
    cleaned = raw_type.strip()
    positions = [idx for delimiter in ("<", "[") if (idx := cleaned.find(delimiter)) > 0]
    if positions:
        return cleaned[: min(positions)].strip()
    return cleaned


def extract_receiver_scope(inner_node: Node, source_bytes: bytes) -> str:
    """Extract the target struct/type name from a Go-style method receiver node."""
    receiver_node = inner_node.child_by_field_name("receiver")
    if receiver_node is None:
        return ""
    stack: list[Node] = [receiver_node]
    while stack:
        current = stack.pop()
        if current.type in RECEIVER_TYPE_NODES:
            type_field = (
                current.child_by_field_name("name") if current.type == "qualified_type" else current
            )
            target = type_field or current
            return strip_generic_type_args(
                slice_utf8(source_bytes, target.start_byte, target.end_byte)
            )
        if current.type == "parameter_declaration":
            param_type = current.child_by_field_name("type")
            if param_type is not None:
                stack.append(param_type)
                continue
        stack.extend(reversed(current.named_children))
    return ""


def extract_transparent_scope(
    inner_node: Node, profile: GrammarProfile, source_bytes: bytes
) -> str:
    """Extract the target type name for transparent scope blocks like Rust impl_item."""
    if inner_node.type not in profile.transparent_scope_nodes:
        return ""
    type_node = inner_node.child_by_field_name("type")
    if type_node is None:
        return ""
    return strip_generic_type_args(
        slice_utf8(source_bytes, type_node.start_byte, type_node.end_byte)
    )


def _extract_uppercase_target(
    name_node: Node | None, value_node: Node | None, source_bytes: bytes
) -> str:
    if name_node is None or name_node.type != "identifier":
        return ""
    if value_node is not None and value_node.type in SKIP_CONSTANT_VALUE_TYPES:
        return ""
    candidate = slice_utf8(source_bytes, name_node.start_byte, name_node.end_byte).strip()
    return candidate if UPPERCASE_CONSTANT_PATTERN.match(candidate) else ""


def extract_uppercase_constant_name(inner_node: Node, source_bytes: bytes) -> str:
    """Extract identifier name when inner_node is a top-level constant assignment/const."""
    if inner_node.type == "assignment":
        return _extract_uppercase_target(
            inner_node.child_by_field_name("left"),
            inner_node.child_by_field_name("right"),
            source_bytes,
        )
    if inner_node.type == "lexical_declaration":
        decl_text = slice_utf8(source_bytes, inner_node.start_byte, inner_node.end_byte).lstrip()
        if decl_text.startswith("const "):
            for child in inner_node.named_children:
                if child.type == "variable_declarator":
                    return _extract_uppercase_target(
                        child.child_by_field_name("name"),
                        child.child_by_field_name("value"),
                        source_bytes,
                    )
    return ""
