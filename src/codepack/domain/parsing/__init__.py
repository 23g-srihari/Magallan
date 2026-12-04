"""Pure language registry and deterministic AST grammar profile contracts."""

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

__all__ = [
    "ALL_LANGUAGE_SPECS",
    "COMPOUND_EXTENSION_TO_LANGUAGE",
    "EXTENSION_TO_LANGUAGE",
    "FILENAME_TO_LANGUAGE",
    "LANGUAGE_SPECS",
    "SHEBANG_TO_LANGUAGE",
    "GrammarProfile",
    "LanguageSpec",
    "detect_language",
    "detect_language_spec",
    "get_language_spec",
    "supported_languages",
]
