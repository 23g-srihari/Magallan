"""Declarative grammar family profiles grouped purely by syntax and AST structure."""

from magallan.domain.parsing.profile_models import (
    ExportStyle,
    GrammarProfile,
    ImportStyle,
    LanguageSpec,
)
from magallan.domain.parsing.profiles_secondary import (
    HDL_SCIENTIFIC_PROFILE,
    MARKUP_CONFIG_PROFILE,
    ML_ALGEBRAIC_PROFILE,
    QUERY_POLICY_PROFILE,
    SCHEMA_IDL_PROFILE,
    SEXP_LISP_PROFILE,
    SHELL_BUILD_PROFILE,
)

INDENT_BLOCK_PROFILE = GrammarProfile(
    profile_name="indent_block",
    function_nodes=frozenset(
        {"function_definition", "async_function_definition", "c_function_definition", "routine"}
    ),
    container_nodes=frozenset({"class_definition", "decorated_definition", "class_name_statement"}),
    struct_nodes=frozenset({"typeDef"}),
    uppercase_constant_nodes=frozenset({"assignment"}),
    import_nodes=frozenset({"import_statement", "import_from_statement", "importStmt"}),
    export_nodes=frozenset({"assignment"}),
    call_nodes=frozenset({"call"}),
    inherit_nodes=frozenset({"superclasses", "argument_list", "extends_statement"}),
    decorator_nodes=frozenset({"decorator"}),
    comment_prefixes=("#",),
    import_style=ImportStyle.PYTHON_FROM,
    export_style=ExportStyle.PYTHON_ALL,
    body_docstring=True,
    colon_indent_collapse=True,
)

ES_MODULE_PROFILE = GrammarProfile(
    profile_name="es_module",
    function_nodes=frozenset(
        {
            "function_declaration",
            "generator_function_declaration",
            "method_definition",
            "arrow_function",
            "function_expression",
            "function_signature",
            "method_signature",
        }
    ),
    container_nodes=frozenset(
        {
            "class_declaration",
            "abstract_class_declaration",
            "module",
            "namespace_declaration",
            "package_declaration",
        }
    ),
    interface_nodes=frozenset({"interface_declaration", "type_alias_declaration"}),
    enum_nodes=frozenset({"enum_declaration"}),
    uppercase_constant_nodes=frozenset({"lexical_declaration"}),
    import_nodes=frozenset({"import_statement"}),
    export_nodes=frozenset({"export_statement"}),
    call_nodes=frozenset({"call_expression", "new_expression"}),
    inherit_nodes=frozenset({"extends_clause", "extends_type_clause"}),
    implement_nodes=frozenset({"implements_clause"}),
    decorator_nodes=frozenset({"decorator"}),
    comment_prefixes=("//", "/*"),
    import_style=ImportStyle.ES_MODULE,
    export_style=ExportStyle.ES_MODULE,
)

CLASS_OOP_PROFILE = GrammarProfile(
    profile_name="class_oop",
    function_nodes=frozenset(
        {
            "method_declaration",
            "constructor_declaration",
            "function_declaration",
            "function_definition",
            "function_signature",
            "method_signature",
            "local_function_statement",
            "getter",
            "setter",
            "class_method_definition",
            "function_statement",
            "func",
        }
    ),
    container_nodes=frozenset(
        {
            "class_declaration",
            "class_definition",
            "class_statement",
            "object_declaration",
            "record_declaration",
            "trait_definition",
            "namespace_declaration",
        }
    ),
    interface_nodes=frozenset({"interface_declaration", "protocol_declaration"}),
    struct_nodes=frozenset({"struct_declaration"}),
    enum_nodes=frozenset({"enum_declaration", "enum_class_body"}),
    import_nodes=frozenset(
        {
            "import_declaration",
            "import_statement",
            "import_or_export",
            "using_directive",
            "import_header",
            "namespace_use_declaration",
            "use_statement",
            "use_clause",
        }
    ),
    call_nodes=frozenset(
        {
            "method_invocation",
            "invocation_expression",
            "call_expression",
            "object_creation_expression",
            "member_call_expression",
            "function_call_expression",
            "scoped_call_expression",
        }
    ),
    inherit_nodes=frozenset(
        {
            "superclass",
            "superclasses",
            "extends_clause",
            "extends_type_clause",
            "extends_interfaces",
            "base_clause",
            "base_class_clause",
            "delegation_specifier",
        }
    ),
    implement_nodes=frozenset(
        {"implements_clause", "super_interfaces", "interfaces", "class_interface_clause"}
    ),
    sibling_body_nodes=frozenset({"function_body"}),
    decorator_nodes=frozenset({"annotation", "marker_annotation", "attribute_list"}),
    comment_prefixes=("//", "/*", "#"),
    infer_i_prefix_interface=True,
)

C_PREPROC_PROFILE = GrammarProfile(
    profile_name="c_preproc",
    function_nodes=frozenset(
        {"function_definition", "function_declaration", "method_definition", "method_declaration"}
    ),
    container_nodes=frozenset(
        {
            "class_specifier",
            "class_declaration",
            "namespace_definition",
            "class_interface",
            "class_implementation",
        }
    ),
    struct_nodes=frozenset({"struct_specifier", "union_specifier"}),
    enum_nodes=frozenset({"enum_specifier"}),
    import_nodes=frozenset({"preproc_include", "import_declaration"}),
    call_nodes=frozenset({"call_expression", "message_expression"}),
    inherit_nodes=frozenset({"base_class_clause", "base_class"}),
    name_fields=frozenset({"name", "declarator"}),
    comment_prefixes=("//", "/*"),
    supports_quoted_local_include=True,
)

SYSTEMS_TRAIT_PROFILE = GrammarProfile(
    profile_name="systems_trait",
    function_nodes=frozenset(
        {
            "function_item",
            "function_signature_item",
            "function_definition",
            "function_declaration",
            "function",
            "procedure_declaration",
            "fn_decl",
            "method",
            "init_declaration",
            "deinit_declaration",
            "subscript_declaration",
            "macro_definition",
        }
    ),
    container_nodes=frozenset(
        {
            "mod_item",
            "contract_declaration",
            "library_declaration",
            "class_declaration",
            "class_definition",
            "extension_declaration",
            "actor_declaration",
        }
    ),
    transparent_scope_nodes=frozenset({"impl_item"}),
    interface_nodes=frozenset({"trait_item", "interface_declaration", "protocol_declaration"}),
    struct_nodes=frozenset({"struct_item", "struct_declaration", "type_item", "type_definition"}),
    enum_nodes=frozenset({"enum_item", "enum_declaration"}),
    constant_nodes=frozenset({"const_item", "static_item"}),
    import_nodes=frozenset(
        {
            "use_declaration",
            "use_statement",
            "import_directive",
            "import_declaration",
            "import",
            "extern_crate_declaration",
        }
    ),
    call_nodes=frozenset(
        {
            "call_expression",
            "macro_invocation",
            "function_call",
            "builtin_function",
            "type_constructor_or_function_call_expression",
        }
    ),
    inherit_nodes=frozenset({"inheritance_specifier"}),
    decorator_nodes=frozenset({"attribute_item", "inner_attribute_item", "attribute"}),
    comment_prefixes=("//", "/*"),
)

GO_PACKAGE_PROFILE = GrammarProfile(
    profile_name="go_package",
    function_nodes=frozenset({"function_declaration", "method_declaration", "func_literal"}),
    container_nodes=frozenset({"type_spec", "module_directive"}),
    interface_nodes=frozenset({"interface_type"}),
    struct_nodes=frozenset({"struct_type"}),
    constant_nodes=frozenset({"const_spec"}),
    import_wrapper_nodes=frozenset({"import_declaration", "require_directive"}),
    import_nodes=frozenset({"import_spec", "require_spec"}),
    call_nodes=frozenset({"call_expression"}),
    comment_prefixes=("//", "/*"),
)

DYNAMIC_SCRIPT_PROFILE = GrammarProfile(
    profile_name="dynamic_script",
    function_nodes=frozenset(
        {
            "method",
            "singleton_method",
            "function_definition",
            "function_declaration",
            "subroutine_declaration_statement",
            "procedure",
        }
    ),
    container_nodes=frozenset(
        {"class", "module", "singleton_class", "package_statement", "module_definition"}
    ),
    struct_nodes=frozenset({"struct_definition"}),
    import_nodes=frozenset(
        {"use_statement", "using_statement", "require_expression", "import_statement"}
    ),
    call_nodes=frozenset(
        {"call", "function_call", "function_call_expression", "call_expression", "command"}
    ),
    inherit_nodes=frozenset({"superclass"}),
    comment_prefixes=("#", "--"),
)

__all__ = [
    "CLASS_OOP_PROFILE",
    "C_PREPROC_PROFILE",
    "DYNAMIC_SCRIPT_PROFILE",
    "ES_MODULE_PROFILE",
    "GO_PACKAGE_PROFILE",
    "HDL_SCIENTIFIC_PROFILE",
    "INDENT_BLOCK_PROFILE",
    "MARKUP_CONFIG_PROFILE",
    "ML_ALGEBRAIC_PROFILE",
    "QUERY_POLICY_PROFILE",
    "SCHEMA_IDL_PROFILE",
    "SEXP_LISP_PROFILE",
    "SHELL_BUILD_PROFILE",
    "SYSTEMS_TRAIT_PROFILE",
    "ExportStyle",
    "GrammarProfile",
    "ImportStyle",
    "LanguageSpec",
]
