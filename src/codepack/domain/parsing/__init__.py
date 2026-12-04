"""Pure language registry and deterministic AST grammar profile contracts."""

from codepack.domain.parsing.chunking import (
    AstBlockSpan,
    clean_comment_lines,
    extract_symbol_signature,
    group_ast_subblocks,
    strip_python_string_quotes,
)
from codepack.domain.parsing.languages import (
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
from codepack.domain.parsing.profiles import GrammarProfile, LanguageSpec
from codepack.domain.parsing.skeleton import (
    BodyCollapseSpan,
    build_minified_shield_text,
    is_minified_source,
    merge_collapse_spans,
    render_collapsed_skeleton,
)

__all__ = [
    "ALL_LANGUAGE_SPECS",
    "COMPOUND_EXTENSION_TO_LANGUAGE",
    "EXTENSION_TO_LANGUAGE",
    "FILENAME_TO_LANGUAGE",
    "LANGUAGE_SPECS",
    "SHEBANG_TO_LANGUAGE",
    "AstBlockSpan",
    "BodyCollapseSpan",
    "GrammarProfile",
    "LanguageSpec",
    "build_minified_shield_text",
    "clean_comment_lines",
    "detect_language",
    "detect_language_spec",
    "extract_symbol_signature",
    "get_language_spec",
    "group_ast_subblocks",
    "is_minified_source",
    "merge_collapse_spans",
    "render_collapsed_skeleton",
    "strip_python_string_quotes",
    "supported_languages",
]
