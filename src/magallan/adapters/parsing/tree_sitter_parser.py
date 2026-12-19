"""Universal deterministic tree-sitter CodeParser adapter."""

import threading
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version

from tree_sitter import Node, Parser, Tree
from tree_sitter_language_pack import get_language_cache_only, get_parser

from magallan.adapters.parsing.ast_helpers import (
    classify_symbol_kind,
    extract_receiver_scope,
    extract_symbol_name,
    extract_transparent_scope,
    find_body_node,
    unwrap_decorated_node,
)
from magallan.adapters.parsing.dependency_extractor import extract_dependency_edges
from magallan.adapters.parsing.encoding import DecodedPayload, decode_source_payload
from magallan.adapters.parsing.skeleton_builder import render_tree_skeleton
from magallan.adapters.parsing.symbol_chunker import (
    FUNCTION_BODY_SCOPE_KINDS,
    SymbolBuildRequest,
    build_chunks_for_symbol,
)
from magallan.config import (
    LimitExceededError,
    MagallanSettings,
    ParsingError,
    UnsupportedLanguageError,
    load_settings,
)
from magallan.domain.contracts import (
    FileSkeleton,
    ParsedFile,
    ParseDiagnostics,
    SymbolChunk,
    SymbolKind,
    normalize_repo_path,
)
from magallan.domain.parsing import LanguageSpec, detect_language_spec
from magallan.domain.parsing import supported_languages as registry_supported_languages
from magallan.domain.tokenization import FastTokenEstimator, compute_file_hash
from magallan.ports import TokenCounter

HEAD_SAMPLE_BYTES = 2048
MAX_SYMBOLS_PER_FILE = 2000
CLASS_METHOD_CONTAINER_KINDS = frozenset(
    {SymbolKind.CLASS, SymbolKind.STRUCT, SymbolKind.INTERFACE, SymbolKind.ENUM}
)
_THREAD_LOCAL_PARSERS = threading.local()


def _resolve_grammar_pack_version() -> str:
    try:
        return version("tree-sitter-language-pack")
    except PackageNotFoundError:
        return "unknown"


GRAMMAR_PACK_VERSION = _resolve_grammar_pack_version()


def _get_thread_parser(grammar_name: str) -> Parser:
    pool: dict[str, Parser] | None = getattr(_THREAD_LOCAL_PARSERS, "parsers", None)
    if pool is None:
        pool = {}
        _THREAD_LOCAL_PARSERS.parsers = pool
    parser = pool.get(grammar_name)
    if parser is not None:
        return parser
    try:
        loaded = get_parser(grammar_name)
    except Exception as exc:
        try:
            loaded = Parser(get_language_cache_only(grammar_name))
        except Exception:
            raise ParsingError(
                f"Failed to load tree-sitter grammar {grammar_name!r}: {exc}",
                context={"grammar_name": grammar_name},
            ) from exc
    pool[grammar_name] = loaded
    return loaded


def _count_syntax_errors(root_node: Node) -> int:
    if not root_node.has_error:
        return 0
    error_count = 0
    stack: list[Node] = [root_node]
    while stack:
        current = stack.pop()
        if current.type == "ERROR" or current.is_missing:
            error_count += 1
        if current.has_error:
            stack.extend(reversed(current.children))
    return error_count if error_count > 0 else 1


def _collect_partial_reasons(
    error_count: int,
    symbols_truncated: bool,
    edges_truncated: bool,
    skeleton_truncated: bool,
    encoding_fallback: bool,
) -> tuple[str, ...]:
    flags = (
        ("syntax_errors", error_count > 0),
        ("symbols_truncated", symbols_truncated),
        ("edges_truncated", edges_truncated),
        ("skeleton_truncated", skeleton_truncated),
        ("encoding_fallback", encoding_fallback),
    )
    return tuple(label for label, is_active in flags if is_active)


def _append_symbol_parts(extracted: list[SymbolChunk], emitted_parts: list[SymbolChunk]) -> bool:
    remaining = MAX_SYMBOLS_PER_FILE - len(extracted)
    if len(emitted_parts) > remaining:
        extracted.extend(emitted_parts[:remaining])
        return True
    extracted.extend(emitted_parts)
    return False


def _push_scoped_children(
    stack: list[tuple[Node, tuple[str, ...], bool]],
    children: tuple[Node, ...] | list[Node],
    scope_path: tuple[str, ...],
    in_class_scope: bool,
) -> None:
    stack.extend((child, scope_path, in_class_scope) for child in reversed(children))


def _next_scope_nodes(
    inner_node: Node, body_node: Node | None, kind: SymbolKind
) -> tuple[Node, ...]:
    if kind in FUNCTION_BODY_SCOPE_KINDS:
        return tuple(body_node.named_children) if body_node is not None else ()
    return tuple(inner_node.named_children)


def _resolve_qualified_scope(
    inner_node: Node,
    source_bytes: bytes,
    scope_path: tuple[str, ...],
    symbol_name: str,
    occurrences: dict[str, int],
) -> tuple[tuple[str, ...], str, int]:
    receiver_scope = extract_receiver_scope(inner_node, source_bytes)
    effective_scope = (*scope_path, receiver_scope) if receiver_scope else scope_path
    qualified_name = ".".join((*effective_scope, symbol_name)) if effective_scope else symbol_name
    occurrence = occurrences.get(qualified_name, 0) + 1
    occurrences[qualified_name] = occurrence
    return effective_scope, qualified_name, occurrence


def _prepare_parse_target(
    file_path: str, source_bytes: bytes, max_file_bytes: int
) -> tuple[str, DecodedPayload, LanguageSpec]:
    try:
        normalized_path = normalize_repo_path(file_path)
    except ValueError as exc:
        raise ParsingError(
            f"Invalid repository file path {file_path!r}: {exc}",
            code="invalid_path",
            context={"file_path": str(file_path)},
        ) from exc
    if len(source_bytes) > max_file_bytes:
        raise LimitExceededError(
            f"File {normalized_path!r} exceeds max_file_bytes ({len(source_bytes)}).",
            context={"file_path": normalized_path, "byte_length": len(source_bytes)},
        )
    decoded = decode_source_payload(source_bytes, normalized_path)
    head_text = decoded.utf8_bytes[:HEAD_SAMPLE_BYTES].decode("utf-8", errors="ignore")
    spec = detect_language_spec(normalized_path, head_text=head_text)
    if spec is None:
        raise UnsupportedLanguageError(
            f"Unsupported or excluded file language for {normalized_path!r}.",
            context={"file_path": normalized_path},
        )
    return normalized_path, decoded, spec


class TreeSitterCodeParser:
    """Thread-safe universal CodeParser backed by per-thread tree-sitter grammars."""

    def __init__(
        self,
        settings: MagallanSettings | None = None,
        token_counter: TokenCounter | None = None,
    ) -> None:
        self._settings = settings or load_settings()
        self._token_counter: TokenCounter = token_counter or FastTokenEstimator()

    def supported_languages(self) -> frozenset[str]:
        """Return all canonical language keys supported by Magallan."""
        return registry_supported_languages()

    def parse_file(
        self,
        file_path: str,
        source_bytes: bytes,
        indexed_at: datetime,
    ) -> ParsedFile:
        """Parse source bytes into immutable AST symbols, '...' skeleton, and edges."""
        normalized_path, decoded, spec = _prepare_parse_target(
            file_path, source_bytes, self._settings.max_file_bytes
        )
        try:
            tree = _get_thread_parser(spec.grammar_name).parse(decoded.utf8_bytes)
            symbols, symbols_truncated = self._extract_symbols(
                tree, normalized_path, spec, decoded.utf8_bytes
            )
            edges, edges_truncated = extract_dependency_edges(
                tree, normalized_path, spec, decoded.utf8_bytes
            )
        except RecursionError as exc:
            raise ParsingError(
                f"AST traversal exceeded depth limit for {normalized_path!r}.",
                code="recursion_limit",
                context={"file_path": normalized_path},
            ) from exc
        error_count = _count_syntax_errors(tree.root_node)
        skeleton_text, token_count, skeleton_truncated = render_tree_skeleton(
            tree, decoded.utf8_bytes, spec, self._settings, self._token_counter
        )
        skeleton = FileSkeleton(
            file_path=normalized_path,
            language=spec.language,
            file_hash=compute_file_hash(source_bytes),
            skeleton_text=skeleton_text,
            token_count=token_count,
            line_count=decoded.line_count,
            indexed_at=indexed_at,
        )
        reasons = _collect_partial_reasons(
            error_count,
            symbols_truncated,
            edges_truncated,
            skeleton_truncated,
            decoded.encoding_fallback,
        )
        diagnostics = ParseDiagnostics(
            parse_errors=error_count,
            symbols_truncated=symbols_truncated,
            edges_truncated=edges_truncated,
            skeleton_truncated=skeleton_truncated,
            encoding_used=decoded.encoding_used,
            encoding_fallback=decoded.encoding_fallback,
            grammar_name=spec.grammar_name,
            grammar_version=GRAMMAR_PACK_VERSION,
            profile_name=spec.language,
            partial_reasons=reasons,
        )
        return ParsedFile(
            file_skeleton=skeleton,
            symbols=tuple(symbols),
            edges=edges,
            diagnostics=diagnostics,
        )

    def _extract_symbols(
        self,
        tree: Tree,
        file_path: str,
        spec: LanguageSpec,
        source_bytes: bytes,
    ) -> tuple[list[SymbolChunk], bool]:
        extracted: list[SymbolChunk] = []
        occurrences: dict[str, int] = {}
        stack: list[tuple[Node, tuple[str, ...], bool]] = [(tree.root_node, (), False)]
        while stack:
            outer_node, scope_path, in_class_scope = stack.pop()
            if outer_node is tree.root_node:
                _push_scoped_children(stack, outer_node.named_children, scope_path, in_class_scope)
                continue
            inner_node = unwrap_decorated_node(outer_node)
            if inner_node.type in spec.profile.transparent_scope_nodes:
                scope_label = extract_transparent_scope(inner_node, spec.profile, source_bytes)
                next_scope = (*scope_path, scope_label) if scope_label else scope_path
                _push_scoped_children(stack, inner_node.named_children, next_scope, True)
                continue
            kind = classify_symbol_kind(
                inner_node, spec.profile, in_class_scope, source_bytes, len(scope_path)
            )
            symbol_name = (
                extract_symbol_name(inner_node, source_bytes, spec.profile) if kind else ""
            )
            if kind is None or not symbol_name:
                _push_scoped_children(stack, outer_node.named_children, scope_path, in_class_scope)
                continue
            if len(extracted) >= MAX_SYMBOLS_PER_FILE:
                return extracted, True
            effective_scope, qualified_name, occurrence = _resolve_qualified_scope(
                inner_node, source_bytes, scope_path, symbol_name, occurrences
            )
            body_node = find_body_node(inner_node, spec.profile)
            request = SymbolBuildRequest(
                outer_node=outer_node,
                body_node=body_node,
                source_bytes=source_bytes,
                spec=spec,
                file_path=file_path,
                kind=kind,
                symbol_name=symbol_name,
                qualified_name=qualified_name,
                occurrence=occurrence,
            )
            emitted_parts, was_split = build_chunks_for_symbol(
                request, self._settings, self._token_counter
            )
            if _append_symbol_parts(extracted, emitted_parts):
                return extracted, True
            if not was_split:
                _push_scoped_children(
                    stack,
                    _next_scope_nodes(inner_node, body_node, kind),
                    (*effective_scope, symbol_name),
                    kind in CLASS_METHOD_CONTAINER_KINDS,
                )
        return extracted, False
