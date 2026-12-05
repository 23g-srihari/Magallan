"""AST symbol chunk construction and bounded giant-function splitting."""

from dataclasses import dataclass

from tree_sitter import Node

from codepack.adapters.parsing.ast_helpers import (
    ROW_TO_LINE_OFFSET,
    collect_inner_blocks,
    extract_docstring,
    slice_utf8,
)
from codepack.adapters.parsing.ast_node_sets import PARENT_ASSIGNMENT_TYPES
from codepack.config import CodePackSettings
from codepack.domain.contracts import (
    SymbolChunk,
    SymbolKind,
    build_symbol_id,
    build_symbol_key,
)
from codepack.domain.parsing import LanguageSpec, extract_symbol_signature, group_ast_subblocks
from codepack.domain.tokenization import compute_symbol_hash
from codepack.ports import TokenCounter

MIN_SUBBLOCK_COUNT = 2
FUNCTION_BODY_SCOPE_KINDS = frozenset({SymbolKind.FUNCTION, SymbolKind.METHOD})
BOUND_ANONYMOUS_FUNCTION_NODES = frozenset({"arrow_function", "function_expression"})


@dataclass(frozen=True, slots=True)
class SymbolBuildRequest:
    """Immutable AST symbol context passed into chunk assembly and splitting."""

    outer_node: Node
    body_node: Node | None
    source_bytes: bytes
    spec: LanguageSpec
    file_path: str
    kind: SymbolKind
    symbol_name: str
    qualified_name: str
    occurrence: int


def _resolve_binding_aware_signature(
    outer_node: Node,
    body_node: Node | None,
    source_bytes: bytes,
    base_signature: str,
) -> str:
    if outer_node.type not in BOUND_ANONYMOUS_FUNCTION_NODES:
        return base_signature
    parent = outer_node.parent
    if parent is None or parent.type not in PARENT_ASSIGNMENT_TYPES:
        return base_signature
    if parent.child_by_field_name("value") != outer_node:
        return base_signature
    end_byte = body_node.start_byte if body_node is not None else outer_node.end_byte
    binding_header = slice_utf8(source_bytes, parent.start_byte, end_byte).strip()
    return binding_header or base_signature


def _fit_part_body(
    signature: str,
    snippet: str,
    token_counter: TokenCounter,
    max_tokens: int,
) -> tuple[str, bool]:
    prefix = f"{signature}\n...\n"
    part_body = f"{prefix}{snippet}"
    if token_counter.count_tokens(part_body) <= max_tokens:
        return part_body, False
    prefix_tokens = token_counter.count_tokens(prefix)
    allowed_snippet_tokens = max(1, max_tokens - prefix_tokens)
    trimmed = token_counter.truncate_to_tokens(snippet, allowed_snippet_tokens).rstrip()
    part_body = f"{prefix}{trimmed}"
    while trimmed and token_counter.count_tokens(part_body) > max_tokens:
        allowed_snippet_tokens = max(0, allowed_snippet_tokens - 1)
        if allowed_snippet_tokens == 0:
            break
        trimmed = token_counter.truncate_to_tokens(snippet, allowed_snippet_tokens).rstrip()
        part_body = f"{prefix}{trimmed}"
    if token_counter.count_tokens(part_body) > max_tokens:
        return token_counter.truncate_to_tokens(part_body, max_tokens), True
    return part_body, True


def _build_part_chunk(
    request: SymbolBuildRequest,
    parent_id: str,
    metadata: tuple[str, str, int],
    part_span: tuple[str, int, int],
    counters: tuple[int, TokenCounter, CodePackSettings],
) -> SymbolChunk:
    signature, docstring, part_index = metadata
    snippet, start_line, end_line = part_span
    part_count, token_counter, settings = counters
    part_body, part_partial = _fit_part_body(
        signature, snippet, token_counter, settings.symbol_max_tokens
    )
    part_qname = f"{request.qualified_name}#part_{part_index}"
    return SymbolChunk(
        symbol_id=build_symbol_id(request.file_path, part_qname, request.occurrence),
        symbol_key=build_symbol_key(
            request.file_path, part_qname, request.kind, signature, request.occurrence
        ),
        file_path=request.file_path,
        language=request.spec.language,
        kind=request.kind,
        name=request.symbol_name,
        qualified_name=part_qname,
        signature=signature,
        docstring=docstring,
        body=part_body,
        start_line=start_line,
        end_line=end_line,
        content_hash=compute_symbol_hash(part_qname, signature, part_body),
        token_count=token_counter.count_tokens(part_body),
        parent_symbol_id=parent_id,
        part_index=part_index,
        part_count=part_count,
        is_partial=part_partial,
    )


def _split_giant_function(
    request: SymbolBuildRequest,
    metadata: tuple[str, str, int, int],
    settings: CodePackSettings,
    token_counter: TokenCounter,
) -> list[SymbolChunk]:
    signature, docstring, start_line, end_line = metadata
    if request.body_node is None:
        return []
    overhead = token_counter.count_tokens(f"{signature}\n...\n")
    inner_budget = max(1, settings.symbol_max_tokens - overhead)
    block_spans = collect_inner_blocks(
        request.body_node, request.source_bytes, token_counter, inner_budget
    )
    windows = group_ast_subblocks(block_spans, inner_budget)
    non_empty_parts = [
        (slice_utf8(request.source_bytes, start_b, end_b).strip(), s_line, e_line)
        for start_b, end_b, s_line, e_line in windows
        if slice_utf8(request.source_bytes, start_b, end_b).strip()
    ]
    part_count = len(non_empty_parts)
    if part_count < MIN_SUBBLOCK_COUNT:
        return []
    parent_id = build_symbol_id(request.file_path, request.qualified_name, request.occurrence)
    summary_body = token_counter.truncate_to_tokens(
        f"{signature}\n    ... ({part_count} parts)", settings.symbol_max_tokens
    )
    parent_chunk = SymbolChunk(
        symbol_id=parent_id,
        symbol_key=build_symbol_key(
            request.file_path, request.qualified_name, request.kind, signature, request.occurrence
        ),
        file_path=request.file_path,
        language=request.spec.language,
        kind=request.kind,
        name=request.symbol_name,
        qualified_name=request.qualified_name,
        signature=signature,
        docstring=docstring,
        body=summary_body,
        start_line=start_line,
        end_line=end_line,
        content_hash=compute_symbol_hash(request.qualified_name, signature, summary_body),
        token_count=token_counter.count_tokens(summary_body),
        part_count=part_count,
    )
    chunks: list[SymbolChunk] = [parent_chunk]
    for part_index, part_span in enumerate(non_empty_parts, start=1):
        chunks.append(
            _build_part_chunk(
                request,
                parent_id,
                (signature, docstring, part_index),
                part_span,
                (part_count, token_counter, settings),
            )
        )
    return chunks


def build_chunks_for_symbol(
    request: SymbolBuildRequest,
    settings: CodePackSettings,
    token_counter: TokenCounter,
) -> tuple[list[SymbolChunk], bool]:
    """Assemble whole or part-split SymbolChunk entries for an extracted AST symbol."""
    outer_node = request.outer_node
    body_node = request.body_node
    effective_end_byte = (
        max(outer_node.end_byte, body_node.end_byte)
        if body_node is not None
        else outer_node.end_byte
    )
    effective_end_row = (
        max(outer_node.end_point.row, body_node.end_point.row)
        if body_node is not None
        else outer_node.end_point.row
    )
    full_text = slice_utf8(request.source_bytes, outer_node.start_byte, effective_end_byte)
    if not full_text.strip():
        return [], False
    body_char_offset = (
        len(slice_utf8(request.source_bytes, outer_node.start_byte, body_node.start_byte))
        if body_node is not None and body_node.start_byte > outer_node.start_byte
        else None
    )
    raw_signature = extract_symbol_signature(full_text, body_char_offset) or request.symbol_name
    signature = _resolve_binding_aware_signature(
        outer_node, body_node, request.source_bytes, raw_signature
    )
    docstring = extract_docstring(outer_node, body_node, request.source_bytes, request.spec.profile)
    start_line = outer_node.start_point.row + ROW_TO_LINE_OFFSET
    end_line = max(start_line, effective_end_row + ROW_TO_LINE_OFFSET)
    total_tokens = token_counter.count_tokens(full_text)
    if (
        request.kind in FUNCTION_BODY_SCOPE_KINDS
        and total_tokens > settings.symbol_max_tokens
        and body_node is not None
    ):
        sub_chunks = _split_giant_function(
            request, (signature, docstring, start_line, end_line), settings, token_counter
        )
        if len(sub_chunks) >= MIN_SUBBLOCK_COUNT + 1:
            return sub_chunks, True
    chunk = SymbolChunk(
        symbol_id=build_symbol_id(request.file_path, request.qualified_name, request.occurrence),
        symbol_key=build_symbol_key(
            request.file_path, request.qualified_name, request.kind, signature, request.occurrence
        ),
        file_path=request.file_path,
        language=request.spec.language,
        kind=request.kind,
        name=request.symbol_name,
        qualified_name=request.qualified_name,
        signature=signature,
        docstring=docstring,
        body=full_text,
        start_line=start_line,
        end_line=end_line,
        content_hash=compute_symbol_hash(request.qualified_name, signature, full_text),
        token_count=total_tokens,
    )
    return [chunk], False
