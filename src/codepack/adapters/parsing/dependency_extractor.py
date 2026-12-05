"""Single-pass iterative Tree-sitter dependency edge extractor."""

from dataclasses import dataclass

from tree_sitter import Node, Tree

from codepack.adapters.parsing.ast_helpers import (
    classify_symbol_kind,
    extract_receiver_scope,
    extract_symbol_name,
    extract_transparent_scope,
    unwrap_decorated_node,
)
from codepack.adapters.parsing.edge_calls import extract_call_or_import_edge
from codepack.adapters.parsing.edge_context import EdgeExtractionContext
from codepack.adapters.parsing.edge_exports import extract_export_edges
from codepack.adapters.parsing.edge_imports import extract_import_edges
from codepack.adapters.parsing.edge_inheritance import extract_inheritance_edges
from codepack.domain.contracts import DependencyEdge, EdgeKind, SymbolKind
from codepack.domain.parsing import MODULE_SCOPE_NAME, LanguageSpec

MAX_EDGES_PER_FILE = 2000
CLASS_LIKE_KINDS = frozenset(
    {SymbolKind.CLASS, SymbolKind.INTERFACE, SymbolKind.STRUCT, SymbolKind.ENUM}
)
INHERITANCE_KINDS = frozenset({SymbolKind.CLASS, SymbolKind.INTERFACE, SymbolKind.STRUCT})
EdgeIdentity = tuple[str, str, str, EdgeKind]


@dataclass(frozen=True, slots=True)
class _WalkFrame:
    node: Node
    scope_path: tuple[str, ...]
    class_scope: str
    in_class_scope: bool


def _push_children(
    stack: list[_WalkFrame],
    parent_node: Node,
    scope_path: tuple[str, ...],
    class_scope: str,
    in_class_scope: bool,
) -> None:
    for child in reversed(parent_node.named_children):
        stack.append(_WalkFrame(child, scope_path, class_scope, in_class_scope))


def _enter_symbol_scope(
    frame: _WalkFrame,
    context: EdgeExtractionContext,
    stack: list[_WalkFrame],
) -> list[DependencyEdge] | None:
    inner_node = unwrap_decorated_node(frame.node)
    if inner_node.type in context.profile.transparent_scope_nodes:
        impl_type = extract_transparent_scope(inner_node, context.profile, context.source_bytes)
        next_scope = (*frame.scope_path, impl_type) if impl_type else frame.scope_path
        next_class = impl_type or frame.class_scope
        edges = extract_inheritance_edges(inner_node, ".".join(next_scope), context)
        _push_children(stack, inner_node, next_scope, next_class, True)
        return edges
    kind = classify_symbol_kind(
        inner_node,
        context.profile,
        frame.in_class_scope,
        context.source_bytes,
        len(frame.scope_path),
    )
    if kind is None:
        return None
    symbol_name = extract_symbol_name(inner_node, context.source_bytes, context.profile)
    if not symbol_name:
        return None
    receiver_scope = extract_receiver_scope(inner_node, context.source_bytes)
    effective_scope = (*frame.scope_path, receiver_scope) if receiver_scope else frame.scope_path
    next_scope = (*effective_scope, symbol_name)
    next_class = receiver_scope or (symbol_name if kind in CLASS_LIKE_KINDS else frame.class_scope)
    edges = (
        extract_inheritance_edges(inner_node, ".".join(next_scope), context)
        if kind in INHERITANCE_KINDS
        else []
    )
    _push_children(stack, inner_node, next_scope, next_class, kind in CLASS_LIKE_KINDS)
    if frame.node.type == "decorated_definition":
        for decorator_node in reversed(frame.node.named_children):
            if decorator_node.type in context.profile.decorator_nodes:
                stack.append(
                    _WalkFrame(
                        decorator_node, frame.scope_path, frame.class_scope, frame.in_class_scope
                    )
                )
    return edges


def _process_node(
    frame: _WalkFrame,
    context: EdgeExtractionContext,
    stack: list[_WalkFrame],
) -> list[DependencyEdge]:
    source_symbol = ".".join(frame.scope_path) if frame.scope_path else MODULE_SCOPE_NAME
    profile = context.profile
    outer_node = frame.node

    if outer_node.type in profile.export_nodes:
        export_edges = extract_export_edges(outer_node, context, source_symbol, frame.scope_path)
        if export_edges:
            declaration_child = outer_node.child_by_field_name("declaration")
            if declaration_child is not None:
                stack.append(
                    _WalkFrame(
                        declaration_child, frame.scope_path, frame.class_scope, frame.in_class_scope
                    )
                )
            return export_edges

    if outer_node.type in profile.import_wrapper_nodes:
        _push_children(stack, outer_node, frame.scope_path, frame.class_scope, frame.in_class_scope)
        return []

    if outer_node.type in profile.import_nodes:
        return extract_import_edges(outer_node, context, source_symbol)

    symbol_edges = _enter_symbol_scope(frame, context, stack)
    if symbol_edges is not None:
        return symbol_edges

    if outer_node.type in profile.call_nodes:
        call_edge, is_import = extract_call_or_import_edge(
            outer_node, context, source_symbol, frame.class_scope
        )
        if not is_import:
            _push_children(
                stack, outer_node, frame.scope_path, frame.class_scope, frame.in_class_scope
            )
        return [call_edge] if call_edge is not None else []

    _push_children(stack, outer_node, frame.scope_path, frame.class_scope, frame.in_class_scope)
    return []


def _record_edge_batch(
    batch: list[DependencyEdge],
    unique_edges: list[DependencyEdge],
    seen_indices: dict[EdgeIdentity, int],
    max_edges: int,
) -> bool:
    for candidate in batch:
        identity = (
            candidate.source_symbol,
            candidate.target_name,
            candidate.target_file or "",
            candidate.kind,
        )
        existing_index = seen_indices.get(identity)
        if existing_index is not None:
            if candidate.line_number < unique_edges[existing_index].line_number:
                unique_edges[existing_index] = candidate
            continue
        if len(unique_edges) >= max_edges:
            return True
        seen_indices[identity] = len(unique_edges)
        unique_edges.append(candidate)
    return False


def extract_dependency_edges(
    tree: Tree,
    source_file: str,
    spec: LanguageSpec,
    source_bytes: bytes,
    max_edges: int = MAX_EDGES_PER_FILE,
) -> tuple[tuple[DependencyEdge, ...], bool]:
    """Extract deduplicated bounded dependency edges and flag whether limit was reached."""
    context = EdgeExtractionContext(
        source_file=source_file,
        spec=spec,
        source_bytes=source_bytes,
    )
    unique_edges: list[DependencyEdge] = []
    seen_indices: dict[EdgeIdentity, int] = {}
    edges_truncated = False
    stack: list[_WalkFrame] = [_WalkFrame(tree.root_node, (), "", False)]
    while stack:
        frame = stack.pop()
        if frame.node == tree.root_node:
            _push_children(
                stack, frame.node, frame.scope_path, frame.class_scope, frame.in_class_scope
            )
            continue
        batch = _process_node(frame, context, stack)
        if _record_edge_batch(batch, unique_edges, seen_indices, max_edges):
            edges_truncated = True
            break
    return tuple(unique_edges), edges_truncated
