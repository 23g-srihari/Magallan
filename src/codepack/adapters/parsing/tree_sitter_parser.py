"""Universal deterministic tree-sitter CodeParser adapter."""

from dataclasses import dataclass
from datetime import datetime
from functools import cache

from tree_sitter import Node, Parser, Tree
from tree_sitter_language_pack import get_parser

from codepack.adapters.parsing.ast_helpers import (
    ROW_TO_LINE_OFFSET,
    classify_symbol_kind,
    collect_inner_blocks,
    extract_docstring,
    extract_symbol_name,
    find_body_node,
    slice_utf8,
    unwrap_decorated_node,
)
from codepack.config import CodePackSettings, ParsingError, load_settings
from codepack.domain.contracts import (
    FileSkeleton,
    SymbolChunk,
    SymbolKind,
    build_symbol_id,
    normalize_repo_path,
)
from codepack.domain.parsing import (
    LanguageSpec,
    detect_language_spec,
    extract_symbol_signature,
    group_ast_subblocks,
    supported_languages,
)
from codepack.domain.tokenization import FastTokenEstimator, compute_file_hash, compute_symbol_hash
from codepack.ports import ParsedFile, TokenCounter

HEAD_SAMPLE_BYTES = 512
MIN_SUBBLOCK_COUNT = 2
SKELETON_PREVIEW_LIMIT = 40


@dataclass(frozen=True, slots=True)
class _SymbolBuildRequest:
    outer_node: Node
    body_node: Node | None
    source_bytes: bytes
    spec: LanguageSpec
    file_path: str
    kind: SymbolKind
    symbol_name: str
    qualified_name: str
    occurrence: int


@cache
def _load_cached_parser(grammar_name: str) -> Parser:
    try:
        return get_parser(grammar_name)
    except Exception as exc:
        raise ParsingError(f"Failed to load tree-sitter grammar {grammar_name!r}: {exc}") from exc


def _count_syntax_errors(root_node: Node) -> int:
    if not root_node.has_error:
        return 0
    error_count = 0
    stack: list[Node] = [root_node]
    while stack:
        current = stack.pop()
        if current.type == "ERROR" or current.is_missing:
            error_count += 1
        elif current.has_error:
            stack.extend(reversed(current.children))
    return max(1, error_count)


class TreeSitterCodeParser:
    """Universal deterministic CodeParser backed by lazy-loaded tree-sitter grammars."""

    def __init__(
        self,
        settings: CodePackSettings | None = None,
        token_counter: TokenCounter | None = None,
    ) -> None:
        self._settings = settings or load_settings()
        self._token_counter: TokenCounter = token_counter or FastTokenEstimator()

    def supported_languages(self) -> frozenset[str]:
        """Return all canonical language keys supported by CodePack."""
        return supported_languages()

    def parse_file(
        self,
        file_path: str,
        source_bytes: bytes,
        indexed_at: datetime,
    ) -> ParsedFile:
        """Parse source bytes into immutable AST symbols, sub-blocks, and parse diagnostics."""
        normalized_path = normalize_repo_path(file_path)
        if len(source_bytes) > self._settings.max_file_bytes:
            raise ParsingError(
                f"File {normalized_path!r} exceeds max_file_bytes ({len(source_bytes)})."
            )
        if b"\x00" in source_bytes:
            raise ParsingError(f"Binary NUL byte detected in source file {normalized_path!r}.")
        head_text = source_bytes[:HEAD_SAMPLE_BYTES].decode("utf-8", errors="ignore")
        spec = detect_language_spec(normalized_path, head_text=head_text)
        if spec is None:
            raise ParsingError(f"Unsupported or excluded file language for {normalized_path!r}.")
        parser = _load_cached_parser(spec.grammar_name)
        tree = parser.parse(source_bytes)
        symbols = self._extract_symbols(tree, normalized_path, spec, source_bytes)
        error_count = _count_syntax_errors(tree.root_node)
        skeleton = self._build_placeholder_skeleton(
            normalized_path, spec, source_bytes, symbols, indexed_at
        )
        return ParsedFile(
            file_skeleton=skeleton,
            symbols=tuple(symbols),
            edges=(),
            parse_errors=error_count,
            is_partial=error_count > 0,
        )

    def _extract_symbols(
        self,
        tree: Tree,
        file_path: str,
        spec: LanguageSpec,
        source_bytes: bytes,
    ) -> list[SymbolChunk]:
        extracted: list[SymbolChunk] = []
        occurrences: dict[str, int] = {}
        stack: list[tuple[Node, tuple[str, ...]]] = [(tree.root_node, ())]
        while stack:
            outer_node, scope_path = stack.pop()
            if outer_node is tree.root_node:
                stack.extend((child, scope_path) for child in reversed(outer_node.named_children))
                continue
            inner_node = unwrap_decorated_node(outer_node)
            kind = classify_symbol_kind(inner_node, spec.profile, scope_path)
            symbol_name = (
                extract_symbol_name(inner_node, source_bytes, spec.profile)
                if kind is not None
                else ""
            )
            if kind is None or not symbol_name:
                stack.extend((child, scope_path) for child in reversed(outer_node.named_children))
                continue
            qualified_name = ".".join((*scope_path, symbol_name)) if scope_path else symbol_name
            occurrence = occurrences.get(qualified_name, 0) + 1
            occurrences[qualified_name] = occurrence
            request = _SymbolBuildRequest(
                outer_node=outer_node,
                body_node=find_body_node(inner_node, spec.profile),
                source_bytes=source_bytes,
                spec=spec,
                file_path=file_path,
                kind=kind,
                symbol_name=symbol_name,
                qualified_name=qualified_name,
                occurrence=occurrence,
            )
            emitted_parts, was_split = self._build_chunks_for_symbol(request)
            extracted.extend(emitted_parts)
            if not was_split:
                child_scope = (*scope_path, symbol_name)
                stack.extend((child, child_scope) for child in reversed(inner_node.named_children))
        return extracted

    def _build_chunks_for_symbol(
        self,
        request: _SymbolBuildRequest,
    ) -> tuple[list[SymbolChunk], bool]:
        outer_node = request.outer_node
        body_node = request.body_node
        full_text = slice_utf8(request.source_bytes, outer_node.start_byte, outer_node.end_byte)
        if not full_text.strip():
            return [], False
        body_char_offset = (
            len(slice_utf8(request.source_bytes, outer_node.start_byte, body_node.start_byte))
            if body_node is not None and body_node.start_byte > outer_node.start_byte
            else None
        )
        signature = extract_symbol_signature(full_text, body_char_offset) or request.symbol_name
        docstring = extract_docstring(
            outer_node, body_node, request.source_bytes, request.spec.profile
        )
        total_tokens = self._token_counter.count_tokens(full_text)
        if (
            request.kind in {SymbolKind.FUNCTION, SymbolKind.METHOD}
            and total_tokens > self._settings.symbol_max_tokens
            and body_node is not None
        ):
            sub_chunks = self._split_giant_function(request, signature, docstring)
            if len(sub_chunks) >= MIN_SUBBLOCK_COUNT:
                return sub_chunks, True
        start_line = outer_node.start_point.row + ROW_TO_LINE_OFFSET
        end_line = max(start_line, outer_node.end_point.row + ROW_TO_LINE_OFFSET)
        chunk = SymbolChunk(
            symbol_id=build_symbol_id(
                request.file_path, request.qualified_name, request.occurrence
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

    def _split_giant_function(
        self,
        request: _SymbolBuildRequest,
        signature: str,
        docstring: str,
    ) -> list[SymbolChunk]:
        if request.body_node is None:
            return []
        block_spans = collect_inner_blocks(
            request.body_node,
            request.source_bytes,
            self._token_counter,
            self._settings.symbol_max_tokens,
        )
        windows = group_ast_subblocks(block_spans, self._settings.symbol_max_tokens)
        if len(windows) < MIN_SUBBLOCK_COUNT:
            return []
        parent_id = build_symbol_id(request.file_path, request.qualified_name, request.occurrence)
        chunks: list[SymbolChunk] = []
        for part_index, (start_b, end_b, start_line, end_line) in enumerate(windows, start=1):
            snippet = slice_utf8(request.source_bytes, start_b, end_b).strip()
            if not snippet:
                continue
            part_body = f"{signature}\n...\n{snippet}"
            part_qname = f"{request.qualified_name}#part_{part_index}"
            chunks.append(
                SymbolChunk(
                    symbol_id=build_symbol_id(request.file_path, part_qname, request.occurrence),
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
                    token_count=self._token_counter.count_tokens(part_body),
                    parent_symbol_id=parent_id,
                )
            )
        return chunks

    def _build_placeholder_skeleton(
        self,
        file_path: str,
        spec: LanguageSpec,
        source_bytes: bytes,
        symbols: list[SymbolChunk],
        indexed_at: datetime,
    ) -> FileSkeleton:
        skeleton_lines = [symbol.signature for symbol in symbols[:SKELETON_PREVIEW_LIMIT]]
        skeleton_text = "\n".join(skeleton_lines)
        line_count = len(source_bytes.splitlines())
        return FileSkeleton(
            file_path=file_path,
            language=spec.language,
            file_hash=compute_file_hash(source_bytes),
            skeleton_text=skeleton_text,
            token_count=self._token_counter.count_tokens(skeleton_text),
            line_count=line_count,
            indexed_at=indexed_at,
        )
