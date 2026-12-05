"""Immutable grammar family profile and language specification contracts."""

from dataclasses import dataclass
from enum import StrEnum

DEFAULT_SELF_RECEIVERS = ("self.", "this.", "cls.", "this->", "$this->", "$this.")


class ImportStyle(StrEnum):
    """Canonical AST import statement extraction strategies."""

    GENERIC = "generic"
    PYTHON_FROM = "python_from"
    ES_MODULE = "es_module"


class ExportStyle(StrEnum):
    """Canonical AST export statement extraction strategies."""

    NONE = "none"
    PYTHON_ALL = "python_all"
    ES_MODULE = "es_module"


@dataclass(frozen=True, slots=True)
class GrammarProfile:
    """Exact declarative AST specification for a family of tree-sitter grammars."""

    profile_name: str
    function_nodes: frozenset[str] = frozenset()
    container_nodes: frozenset[str] = frozenset()
    transparent_scope_nodes: frozenset[str] = frozenset()
    interface_nodes: frozenset[str] = frozenset()
    struct_nodes: frozenset[str] = frozenset()
    enum_nodes: frozenset[str] = frozenset()
    heading_nodes: frozenset[str] = frozenset()
    rule_nodes: frozenset[str] = frozenset()
    section_nodes: frozenset[str] = frozenset()
    key_nodes: frozenset[str] = frozenset()
    constant_nodes: frozenset[str] = frozenset()
    uppercase_constant_nodes: frozenset[str] = frozenset()
    import_nodes: frozenset[str] = frozenset()
    import_wrapper_nodes: frozenset[str] = frozenset()
    export_nodes: frozenset[str] = frozenset()
    call_nodes: frozenset[str] = frozenset()
    inherit_nodes: frozenset[str] = frozenset()
    implement_nodes: frozenset[str] = frozenset()
    body_fields: frozenset[str] = frozenset({"body"})
    sibling_body_nodes: frozenset[str] = frozenset()
    name_fields: frozenset[str] = frozenset({"name"})
    decorator_nodes: frozenset[str] = frozenset()
    comment_prefixes: tuple[str, ...] = ("//",)
    self_receiver_prefixes: tuple[str, ...] = DEFAULT_SELF_RECEIVERS
    import_style: ImportStyle = ImportStyle.GENERIC
    export_style: ExportStyle = ExportStyle.NONE
    body_docstring: bool = False
    colon_indent_collapse: bool = False
    infer_i_prefix_interface: bool = False
    supports_quoted_local_include: bool = False
    collapse_bodies: bool = True
    call_def_keywords: frozenset[str] = frozenset()
    call_container_keywords: frozenset[str] = frozenset()
    call_import_keywords: frozenset[str] = frozenset()
    sexp_def_keywords: frozenset[str] = frozenset()
    sexp_container_keywords: frozenset[str] = frozenset()
    sexp_import_keywords: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class LanguageSpec:
    """Canonical language identity, tree-sitter grammar key, file matchers, and AST profile."""

    language: str
    grammar_name: str
    display_name: str
    profile: GrammarProfile
    extensions: tuple[str, ...] = ()
    filenames: tuple[str, ...] = ()
    shebangs: tuple[str, ...] = ()
    call_import_names: frozenset[str] = frozenset()
    default_import_extension: str = ""
