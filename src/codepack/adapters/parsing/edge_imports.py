"""Tree-sitter AST import dependency extractors across all grammar profiles."""

from collections.abc import Callable
from typing import TypeAlias

from tree_sitter import Node

from codepack.adapters.parsing.ast_helpers import ROW_TO_LINE_OFFSET
from codepack.adapters.parsing.edge_context import EdgeExtractionContext
from codepack.domain.contracts import DependencyEdge, EdgeKind
from codepack.domain.parsing import ImportStyle, strip_wrapping_quotes

IMPORT_KEYWORDS = (
    "import ",
    "using ",
    "use ",
    "include ",
    "open ",
    "require ",
    "source ",
    "library ",
    "with ",
    "uses ",
    "FROM ",
)
BARE_IMPORT_KEYWORDS = frozenset(keyword.strip() for keyword in IMPORT_KEYWORDS)
IMPORT_PATH_CHILD_TYPES = frozenset({"import_path"})

_ImportHandler: TypeAlias = Callable[
    [Node, EdgeExtractionContext, str, int],
    list[DependencyEdge],
]


def _build_dotted_wildcard_edge(
    module_raw: str,
    context: EdgeExtractionContext,
    source_symbol: str,
    line_number: int,
) -> list[DependencyEdge]:
    wildcard_target = (
        f"{module_raw}*" if (not module_raw or module_raw.endswith(".")) else f"{module_raw}.*"
    )
    target_file = context.resolve_import_path(module_raw)
    edge = context.build_edge(
        source_symbol,
        wildcard_target,
        kind=EdgeKind.IMPORTS,
        line_number=line_number,
        target_file=target_file,
    )
    return [edge] if edge is not None else []


def _collect_python_import_from(
    node: Node,
    context: EdgeExtractionContext,
    source_symbol: str,
    line_number: int,
) -> list[DependencyEdge]:
    module_node = node.child_by_field_name("module_name")
    imported_nodes = node.children_by_field_name("name")
    if module_node is None:
        named_children = list(node.named_children)
        if named_children and named_children[0].type in {"relative_import", "dotted_name"}:
            module_node = named_children[0]
            imported_nodes = named_children[1:]
    module_raw = context.text(module_node) if module_node is not None else ""
    has_wildcard = any(child.type == "wildcard_import" for child in node.named_children)
    if not imported_nodes:
        if has_wildcard:
            return _build_dotted_wildcard_edge(module_raw, context, source_symbol, line_number)
        target_file = context.resolve_import_path(module_raw)
        edge = context.build_edge(
            source_symbol,
            module_raw,
            kind=EdgeKind.IMPORTS,
            line_number=line_number,
            target_file=target_file,
        )
        return [edge] if edge is not None else []
    edges: list[DependencyEdge] = []
    for item_node in imported_nodes:
        name_child = item_node.child_by_field_name("name")
        symbol_token = (
            context.text(name_child) if name_child is not None else context.text(item_node)
        )
        joiner = "" if (not module_raw or module_raw.endswith(".")) else "."
        target_text = f"{module_raw}{joiner}{symbol_token}"
        spec_for_file = target_text if module_raw == "." else module_raw
        target_file = context.resolve_import_path(spec_for_file)
        edge = context.build_edge(
            source_symbol,
            target_text,
            kind=EdgeKind.IMPORTS,
            line_number=line_number,
            target_file=target_file,
        )
        if edge is not None:
            edges.append(edge)
    return edges


def _extract_python_import_edges(
    node: Node, context: EdgeExtractionContext, source_symbol: str, line_number: int
) -> list[DependencyEdge]:
    if node.type == "import_from_statement":
        return _collect_python_import_from(node, context, source_symbol, line_number)
    edges: list[DependencyEdge] = []
    for child in node.named_children:
        target_node = child.child_by_field_name("name") if child.type == "aliased_import" else child
        if target_node is None:
            continue
        edge = context.build_edge(
            source_symbol, context.text(target_node), kind=EdgeKind.IMPORTS, line_number=line_number
        )
        if edge is not None:
            edges.append(edge)
    return edges


def _extract_es_import_statement(
    node: Node, context: EdgeExtractionContext, source_symbol: str, line_number: int
) -> list[DependencyEdge]:
    source_node = node.child_by_field_name("source")
    if source_node is None and node.named_children:
        source_node = node.named_children[0]
    if source_node is None:
        return []
    module_spec = strip_wrapping_quotes(context.text(source_node))
    target_file = context.resolve_import_path(module_spec)
    edge = context.build_edge(
        source_symbol,
        module_spec,
        kind=EdgeKind.IMPORTS,
        line_number=line_number,
        target_file=target_file,
    )
    return [edge] if edge is not None else []


def _collect_scoped_use_edges(
    node: Node, context: EdgeExtractionContext, source_symbol: str, line_number: int
) -> list[DependencyEdge]:
    argument_node = node.child_by_field_name("argument") or (
        node.named_children[-1] if node.named_children else None
    )
    if argument_node is None:
        return []
    is_public = any(child.type == "visibility_modifier" for child in node.named_children)
    if argument_node.type == "scoped_use_list":
        path_node = argument_node.child_by_field_name("path")
        list_node = argument_node.child_by_field_name("list")
        prefix = context.text(path_node) if path_node is not None else ""
        entries = list(list_node.named_children) if list_node is not None else []
        targets = [
            prefix
            if context.text(entry) == "self"
            else (f"{prefix}::{context.text(entry)}" if prefix else context.text(entry))
            for entry in entries
            if context.text(entry)
        ] or ([prefix] if prefix else [])
    else:
        raw_use = context.text(argument_node).removesuffix(";").strip()
        targets = [raw_use] if raw_use else []
    edges: list[DependencyEdge] = []
    for target in targets:
        clean_target = strip_wrapping_quotes(target)
        import_edge = context.build_edge(
            source_symbol, clean_target, kind=EdgeKind.IMPORTS, line_number=line_number
        )
        if import_edge is not None:
            edges.append(import_edge)
        if is_public:
            export_edge = context.build_edge(
                source_symbol, clean_target, kind=EdgeKind.EXPORTS, line_number=line_number
            )
            if export_edge is not None:
                edges.append(export_edge)
    return edges


def _extract_preproc_include_edges(
    node: Node, context: EdgeExtractionContext, source_symbol: str, line_number: int
) -> list[DependencyEdge]:
    path_node = node.child_by_field_name("path") or (
        node.named_children[0] if node.named_children else None
    )
    if path_node is None:
        return []
    raw_include = context.text(path_node)
    is_quoted = path_node.type in {
        "string_literal",
        "double_quoted_string",
    } or raw_include.startswith('"')
    clean_include = strip_wrapping_quotes(raw_include)
    target_file = context.resolve_import_path(clean_include, is_quoted=is_quoted)
    edge = context.build_edge(
        source_symbol,
        clean_include,
        kind=EdgeKind.IMPORTS,
        line_number=line_number,
        target_file=target_file,
    )
    return [edge] if edge is not None else []


def _extract_spec_node_import(
    node: Node, context: EdgeExtractionContext, source_symbol: str, line_number: int
) -> list[DependencyEdge]:
    path_node = node.child_by_field_name("path") or (
        node.named_children[0] if node.named_children else None
    )
    if path_node is None:
        return []
    module_path = strip_wrapping_quotes(context.text(path_node))
    edge = context.build_edge(
        source_symbol, module_path, kind=EdgeKind.IMPORTS, line_number=line_number
    )
    return [edge] if edge is not None else []


def _find_nested_import_path(node: Node, context: EdgeExtractionContext) -> str | None:
    stack: list[Node] = list(reversed(node.named_children))
    while stack:
        child = stack.pop()
        if child.type in IMPORT_PATH_CHILD_TYPES:
            return context.text(child)
        stack.extend(reversed(child.named_children))
    return None


def _extract_generic_import_edge(
    node: Node, context: EdgeExtractionContext, source_symbol: str, line_number: int
) -> list[DependencyEdge]:
    field_node = node.child_by_field_name("source") or node.child_by_field_name("path")
    if field_node is not None:
        raw_spec = context.text(field_node)
    elif (
        not node.named_children
        and context.text(node) in BARE_IMPORT_KEYWORDS
        and node.next_named_sibling is not None
    ):
        raw_spec = context.text(node.next_named_sibling)
    else:
        raw_spec = _find_nested_import_path(node, context) or context.text(node)
    for keyword in IMPORT_KEYWORDS:
        if raw_spec.startswith(keyword):
            raw_spec = raw_spec[len(keyword) :]
            break
    clean_spec = strip_wrapping_quotes(raw_spec.rstrip(";").strip())
    target_file = context.resolve_import_path(clean_spec)
    edge = context.build_edge(
        source_symbol,
        clean_spec,
        kind=EdgeKind.IMPORTS,
        line_number=line_number,
        target_file=target_file,
    )
    return [edge] if edge is not None else []


STYLE_NODE_IMPORT_HANDLERS: dict[tuple[ImportStyle, str], _ImportHandler] = {
    (ImportStyle.PYTHON_FROM, "import_statement"): _extract_python_import_edges,
    (ImportStyle.PYTHON_FROM, "import_from_statement"): _extract_python_import_edges,
    (ImportStyle.ES_MODULE, "import_statement"): _extract_es_import_statement,
}

NODE_IMPORT_HANDLERS: dict[str, _ImportHandler] = {
    "import_spec": _extract_spec_node_import,
    "require_spec": _extract_spec_node_import,
    "use_declaration": _collect_scoped_use_edges,
    "preproc_include": _extract_preproc_include_edges,
    "include_compiler_directive": _extract_preproc_include_edges,
}


def extract_import_edges(
    node: Node, context: EdgeExtractionContext, source_symbol: str
) -> list[DependencyEdge]:
    """Extract normalized import edges declaratively across all grammar profiles."""
    line_number = node.start_point.row + ROW_TO_LINE_OFFSET
    handler = (
        STYLE_NODE_IMPORT_HANDLERS.get((context.profile.import_style, node.type))
        or NODE_IMPORT_HANDLERS.get(node.type)
        or _extract_generic_import_edge
    )
    return handler(node, context, source_symbol, line_number)
