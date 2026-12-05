"""Tree-sitter AST export dependency extractors across grammar profiles."""

from collections.abc import Callable
from typing import TypeAlias

from tree_sitter import Node

from codepack.adapters.parsing.ast_helpers import ROW_TO_LINE_OFFSET, extract_symbol_name
from codepack.adapters.parsing.edge_context import EdgeExtractionContext
from codepack.domain.contracts import DependencyEdge, EdgeKind
from codepack.domain.parsing import MODULE_SCOPE_NAME, ExportStyle, strip_wrapping_quotes

_ExportHandler: TypeAlias = Callable[
    [Node, EdgeExtractionContext, str, tuple[str, ...]],
    list[DependencyEdge],
]


def _extract_python_all_exports(node: Node, context: EdgeExtractionContext) -> list[DependencyEdge]:
    left_node = node.child_by_field_name("left")
    right_node = node.child_by_field_name("right")
    if left_node is None or right_node is None or context.text(left_node) != "__all__":
        return []
    line_number = node.start_point.row + ROW_TO_LINE_OFFSET
    edges: list[DependencyEdge] = []
    for element in right_node.named_children:
        if element.type == "string":
            exported_name = strip_wrapping_quotes(context.text(element))
            edge = context.build_edge(
                MODULE_SCOPE_NAME, exported_name, kind=EdgeKind.EXPORTS, line_number=line_number
            )
            if edge is not None:
                edges.append(edge)
    return edges


def _collect_es_clause_exports(
    node: Node, context: EdgeExtractionContext, source_symbol: str, target_file: str | None
) -> list[DependencyEdge]:
    line_number = node.start_point.row + ROW_TO_LINE_OFFSET
    clause_edges: list[DependencyEdge] = []
    for child in node.named_children:
        if child.type != "export_clause":
            continue
        for spec_node in child.named_children:
            if spec_node.type != "export_specifier":
                continue
            alias_node = spec_node.child_by_field_name("alias")
            orig_node = spec_node.child_by_field_name("name")
            target_node = alias_node or orig_node or spec_node
            name_text = context.text(target_node)
            clause_edge = context.build_edge(
                source_symbol,
                name_text,
                kind=EdgeKind.EXPORTS,
                line_number=line_number,
                target_file=target_file,
            )
            if clause_edge is not None:
                clause_edges.append(clause_edge)
    return clause_edges


def _extract_es_export_statement(
    node: Node, context: EdgeExtractionContext, source_symbol: str
) -> list[DependencyEdge]:
    line_number = node.start_point.row + ROW_TO_LINE_OFFSET
    source_node = node.child_by_field_name("source")
    module_spec = strip_wrapping_quotes(context.text(source_node)) if source_node else ""
    target_file = context.resolve_import_path(module_spec) if module_spec else None
    edges: list[DependencyEdge] = []
    if module_spec:
        import_edge = context.build_edge(
            source_symbol,
            module_spec,
            kind=EdgeKind.IMPORTS,
            line_number=line_number,
            target_file=target_file,
        )
        if import_edge is not None:
            edges.append(import_edge)
    declaration_node = node.child_by_field_name("declaration")
    if declaration_node is not None:
        declared_name = extract_symbol_name(declaration_node, context.source_bytes, context.profile)
        if (
            not declared_name
            and declaration_node.type == "lexical_declaration"
            and declaration_node.named_children
        ):
            name_child = declaration_node.named_children[0].child_by_field_name("name")
            declared_name = context.text(name_child) if name_child is not None else ""
        export_edge = context.build_edge(
            source_symbol, declared_name, kind=EdgeKind.EXPORTS, line_number=line_number
        )
        if export_edge is not None:
            edges.append(export_edge)
        return edges
    clause_edges = _collect_es_clause_exports(node, context, source_symbol, target_file)
    edges.extend(clause_edges)
    if not clause_edges and module_spec:
        star_edge = context.build_edge(
            source_symbol,
            f"{module_spec}.*",
            kind=EdgeKind.EXPORTS,
            line_number=line_number,
            target_file=target_file,
        )
        if star_edge is not None:
            edges.append(star_edge)
    return edges


def _extract_top_level_python_exports(
    node: Node,
    context: EdgeExtractionContext,
    _source_symbol: str,
    scope_path: tuple[str, ...],
) -> list[DependencyEdge]:
    if scope_path:
        return []
    return _extract_python_all_exports(node, context)


def _extract_es_exports(
    node: Node,
    context: EdgeExtractionContext,
    source_symbol: str,
    _scope_path: tuple[str, ...],
) -> list[DependencyEdge]:
    return _extract_es_export_statement(node, context, source_symbol)


EXPORT_STYLE_HANDLERS: dict[ExportStyle, _ExportHandler] = {
    ExportStyle.ES_MODULE: _extract_es_exports,
    ExportStyle.PYTHON_ALL: _extract_top_level_python_exports,
}


def extract_export_edges(
    node: Node, context: EdgeExtractionContext, source_symbol: str, scope_path: tuple[str, ...]
) -> list[DependencyEdge]:
    """Extract declared module exports using the profile's declarative export_style."""
    handler = EXPORT_STYLE_HANDLERS.get(context.profile.export_style)
    if handler is None:
        return []
    return handler(node, context, source_symbol, scope_path)
