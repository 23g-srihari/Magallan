"""Tree-sitter AST inheritance and interface implementation dependency extractors."""

from collections.abc import Callable
from typing import TypeAlias

from tree_sitter import Node

from codepack.adapters.parsing.ast_helpers import ROW_TO_LINE_OFFSET
from codepack.adapters.parsing.edge_context import EdgeExtractionContext
from codepack.domain.contracts import DependencyEdge, EdgeKind

MIN_I_PREFIX_LEN = 2
SKIP_CLAUSE_NODES = frozenset({"keyword_argument", "access_specifier", "comment"})
TYPE_LEAF_NODES = frozenset(
    {
        "identifier",
        "type_identifier",
        "simple_identifier",
        "name",
        "scoped_identifier",
        "scoped_type_identifier",
        "qualified_identifier",
        "qualified_name",
        "attribute",
        "constant",
        "generic_type",
        "user_type",
    }
)

_HeritageHandler: TypeAlias = Callable[
    [Node, EdgeExtractionContext],
    list[tuple[str, EdgeKind]],
]


def _strip_type_arguments(type_text: str) -> str:
    cleaned = type_text.strip()
    positions = [idx for delimiter in ("<", "[", "(") if (idx := cleaned.find(delimiter)) > 0]
    if positions:
        return cleaned[: min(positions)].strip()
    return cleaned


def _extract_type_names_from_clause(clause_node: Node, context: EdgeExtractionContext) -> list[str]:
    names: list[str] = []
    stack: list[Node] = list(reversed(clause_node.named_children))
    while stack:
        candidate = stack.pop()
        if candidate.type in SKIP_CLAUSE_NODES:
            continue
        if candidate.type in TYPE_LEAF_NODES:
            clean_type = _strip_type_arguments(context.text(candidate))
            if clean_type:
                names.append(clean_type)
            continue
        stack.extend(reversed(candidate.named_children))
    return names


def _classify_base_list_edge(base_name: str, context: EdgeExtractionContext) -> EdgeKind:
    is_prefixed_interface = (
        context.profile.infer_i_prefix_interface
        and len(base_name) >= MIN_I_PREFIX_LEN
        and base_name[0] == "I"
        and base_name[1].isupper()
    )
    return EdgeKind.IMPLEMENTS if is_prefixed_interface else EdgeKind.INHERITS


def _collect_class_heritage_pairs(
    child: Node, context: EdgeExtractionContext
) -> list[tuple[str, EdgeKind]]:
    pairs: list[tuple[str, EdgeKind]] = []
    for heritage_part in child.named_children:
        edge_kind = (
            EdgeKind.IMPLEMENTS
            if heritage_part.type in context.profile.implement_nodes
            else EdgeKind.INHERITS
        )
        for base_name in _extract_type_names_from_clause(heritage_part, context):
            pairs.append((base_name, edge_kind))
    return pairs


def _collect_base_list_pairs(
    child: Node, context: EdgeExtractionContext
) -> list[tuple[str, EdgeKind]]:
    return [
        (base_name, _classify_base_list_edge(base_name, context))
        for base_name in _extract_type_names_from_clause(child, context)
    ]


HERITAGE_CLAUSE_HANDLERS: dict[str, _HeritageHandler] = {
    "class_heritage": _collect_class_heritage_pairs,
    "base_list": _collect_base_list_pairs,
}


def _collect_heritage_pairs(
    child: Node, context: EdgeExtractionContext
) -> list[tuple[str, EdgeKind]]:
    handler = HERITAGE_CLAUSE_HANDLERS.get(child.type)
    if handler is not None:
        return handler(child, context)
    clause_rules = (
        (context.profile.inherit_nodes, EdgeKind.INHERITS),
        (context.profile.implement_nodes, EdgeKind.IMPLEMENTS),
    )
    for node_set, edge_kind in clause_rules:
        if child.type in node_set:
            return [(name, edge_kind) for name in _extract_type_names_from_clause(child, context)]
    return []


def extract_inheritance_edges(
    inner_node: Node,
    qualified_name: str,
    context: EdgeExtractionContext,
) -> list[DependencyEdge]:
    """Extract INHERITS and IMPLEMENTS edges declaratively using profile clause sets."""
    line_number = inner_node.start_point.row + ROW_TO_LINE_OFFSET
    if inner_node.type == "impl_item":
        trait_node = inner_node.child_by_field_name("trait")
        if trait_node is None:
            return []
        trait_name = _strip_type_arguments(context.text(trait_node))
        edge = context.build_edge(
            qualified_name, trait_name, kind=EdgeKind.IMPLEMENTS, line_number=line_number
        )
        return [edge] if edge is not None else []
    edges: list[DependencyEdge] = []
    superclasses_node = inner_node.child_by_field_name("superclasses")
    if superclasses_node is not None and superclasses_node.type in context.profile.inherit_nodes:
        for base_name in _extract_type_names_from_clause(superclasses_node, context):
            edge = context.build_edge(
                qualified_name, base_name, kind=EdgeKind.INHERITS, line_number=line_number
            )
            if edge is not None:
                edges.append(edge)
    for child in inner_node.named_children:
        for base_name, edge_kind in _collect_heritage_pairs(child, context):
            edge = context.build_edge(
                qualified_name, base_name, kind=edge_kind, line_number=line_number
            )
            if edge is not None:
                edges.append(edge)
    return edges
