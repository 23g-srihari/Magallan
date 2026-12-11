"""Tree-sitter AST function call and declarative call-import edge extractors."""

from tree_sitter import Node

from magallan.adapters.parsing.ast_helpers import ROW_TO_LINE_OFFSET
from magallan.adapters.parsing.edge_context import EdgeExtractionContext
from magallan.domain.contracts import DependencyEdge, EdgeKind
from magallan.domain.parsing import normalize_callee_target, strip_wrapping_quotes

CALLEE_SKIP_TYPES = frozenset({"arrow_function", "function_expression", "lambda", "ERROR"})
MEMBER_CHAIN_NODES = frozenset(
    {
        "attribute",
        "member_expression",
        "member_access_expression",
        "selector_expression",
        "field_expression",
    }
)


def _first_call_argument_text(call_node: Node, context: EdgeExtractionContext) -> str:
    arguments_node = call_node.child_by_field_name("arguments")
    if arguments_node is None:
        arguments_node = next(
            (child for child in call_node.named_children if child.type == "arguments"),
            None,
        )
    if arguments_node is not None and arguments_node.named_children:
        return strip_wrapping_quotes(context.text(arguments_node.named_children[0]))
    shell_args = call_node.children_by_field_name("argument")
    if shell_args:
        return strip_wrapping_quotes(context.text(shell_args[0]))
    for child in call_node.named_children[1:]:
        if child.type != "comment":
            return strip_wrapping_quotes(context.text(child))
    return ""


def _resolve_receiver_member_call(
    call_node: Node,
    receiver_field: str,
    member_field: str,
    context: EdgeExtractionContext,
) -> str:
    method_node = call_node.child_by_field_name(member_field)
    if method_node is None or method_node.has_error:
        return ""
    method_name = context.text(method_node)
    receiver_node = call_node.child_by_field_name(receiver_field)
    if receiver_node is None or receiver_node.type in context.profile.call_nodes:
        return method_name
    return f"{context.text(receiver_node)}.{method_name}"


def _find_callee_expression(call_node: Node) -> Node | None:
    for field_key in ("function", "constructor", "macro", "type", "target", "callee", "expr"):
        callee_node = call_node.child_by_field_name(field_key)
        if callee_node is not None:
            return callee_node
    return call_node.named_children[0] if call_node.named_children else None


def _resolve_member_chain_text(callee_node: Node, context: EdgeExtractionContext) -> str:
    receiver = (
        callee_node.child_by_field_name("object")
        or callee_node.child_by_field_name("operand")
        or callee_node.child_by_field_name("value")
    )
    member = (
        callee_node.child_by_field_name("attribute")
        or callee_node.child_by_field_name("property")
        or callee_node.child_by_field_name("field")
        or callee_node.child_by_field_name("name")
    )
    if receiver is not None and receiver.type in context.profile.call_nodes and member is not None:
        return context.text(member)
    return context.text(callee_node)


def _resolve_raw_callee(call_node: Node, context: EdgeExtractionContext) -> str:
    if (
        call_node.child_by_field_name("object") is not None
        and call_node.child_by_field_name("name") is not None
    ):
        return _resolve_receiver_member_call(call_node, "object", "name", context)
    if call_node.child_by_field_name("method") is not None:
        return _resolve_receiver_member_call(call_node, "receiver", "method", context)
    callee_node = _find_callee_expression(call_node)
    if callee_node is None or callee_node.has_error or callee_node.type in CALLEE_SKIP_TYPES:
        return ""
    if callee_node.type == "subscript":
        value_node = callee_node.child_by_field_name("value")
        callee_node = value_node if value_node is not None else callee_node
    if callee_node.type in MEMBER_CHAIN_NODES:
        return _resolve_member_chain_text(callee_node, context)
    return context.text(callee_node)


def extract_call_or_import_edge(
    call_node: Node,
    context: EdgeExtractionContext,
    source_symbol: str,
    class_scope: str,
) -> tuple[DependencyEdge | None, bool]:
    """Extract CALLS edge or declarative call-import IMPORTS edge from a call AST node."""
    line_number = call_node.start_point.row + ROW_TO_LINE_OFFSET
    raw_callee = _resolve_raw_callee(call_node, context)
    is_sexp = call_node.type in {"list", "list_lit", "tuple"}
    if is_sexp and raw_callee in (
        context.profile.sexp_def_keywords | context.profile.sexp_container_keywords
    ):
        return None, False
    is_import_call = (
        raw_callee in context.spec.call_import_names
        or raw_callee in context.profile.call_import_keywords
        or (is_sexp and raw_callee in context.profile.sexp_import_keywords)
    )
    if is_import_call:
        import_target = _first_call_argument_text(call_node, context)
        if import_target:
            target_file = context.resolve_import_path(import_target)
            edge = context.build_edge(
                source_symbol,
                import_target,
                kind=EdgeKind.IMPORTS,
                line_number=line_number,
                target_file=target_file,
            )
            return edge, True
        return None, False
    if raw_callee in (context.profile.call_def_keywords | context.profile.call_container_keywords):
        return None, False
    normalized = normalize_callee_target(
        raw_callee,
        class_scope=class_scope,
        receiver_prefixes=context.profile.self_receiver_prefixes,
    )
    if not normalized:
        return None, False
    edge = context.build_edge(
        source_symbol, normalized, kind=EdgeKind.CALLS, line_number=line_number
    )
    return edge, False
