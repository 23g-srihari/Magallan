"""Pure language registry and deterministic AST grammar profile contracts."""

from magallan.domain.parsing.chunking import (
    AstBlockSpan,
    clean_comment_lines,
    extract_symbol_signature,
    group_ast_subblocks,
    strip_python_string_quotes,
)
from magallan.domain.parsing.dependencies import (
    MODULE_SCOPE_NAME,
    build_edge_dedup_key,
    deduplicate_edges,
    normalize_callee_target,
    resolve_relative_target_file,
    strip_wrapping_quotes,
)
from magallan.domain.parsing.languages import (
    ALL_LANGUAGE_SPECS,
    COMPOUND_EXTENSION_TO_LANGUAGE,
    EXTENSION_TO_LANGUAGE,
    FILENAME_TO_LANGUAGE,
    LANGUAGE_SPECS,
    SHEBANG_TO_LANGUAGE,
    detect_language,
    detect_language_spec,
    get_language_spec,
    supported_languages,
)
from magallan.domain.parsing.profile_models import (
    DEFAULT_SELF_RECEIVERS,
    ExportStyle,
    ImportStyle,
)
from magallan.domain.parsing.profiles import GrammarProfile, LanguageSpec
from magallan.domain.parsing.skeleton import (
    BodyCollapseSpan,
    build_minified_shield_text,
    is_minified_source,
    merge_collapse_spans,
    render_collapsed_skeleton,
)

__all__ = [
    "ALL_LANGUAGE_SPECS",
    "COMPOUND_EXTENSION_TO_LANGUAGE",
    "DEFAULT_SELF_RECEIVERS",
    "EXTENSION_TO_LANGUAGE",
    "FILENAME_TO_LANGUAGE",
    "LANGUAGE_SPECS",
    "MODULE_SCOPE_NAME",
    "SHEBANG_TO_LANGUAGE",
    "AstBlockSpan",
    "BodyCollapseSpan",
    "ExportStyle",
    "GrammarProfile",
    "ImportStyle",
    "LanguageSpec",
    "build_edge_dedup_key",
    "build_minified_shield_text",
    "clean_comment_lines",
    "deduplicate_edges",
    "detect_language",
    "detect_language_spec",
    "extract_symbol_signature",
    "get_language_spec",
    "group_ast_subblocks",
    "is_minified_source",
    "merge_collapse_spans",
    "normalize_callee_target",
    "render_collapsed_skeleton",
    "resolve_relative_target_file",
    "strip_python_string_quotes",
    "strip_wrapping_quotes",
    "supported_languages",
]
