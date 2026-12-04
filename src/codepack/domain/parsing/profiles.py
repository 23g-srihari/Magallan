"""Deterministic AST grammar family profiles and immutable language specification contracts."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GrammarProfile:
    """Exact AST node-type specification for a family of tree-sitter grammars."""

    profile_name: str
    function_nodes: frozenset[str] = frozenset()
    container_nodes: frozenset[str] = frozenset()
    interface_nodes: frozenset[str] = frozenset()
    struct_nodes: frozenset[str] = frozenset()
    enum_nodes: frozenset[str] = frozenset()
    import_nodes: frozenset[str] = frozenset()
    call_nodes: frozenset[str] = frozenset()
    body_fields: frozenset[str] = frozenset({"body"})
    name_fields: frozenset[str] = frozenset({"name"})
    decorator_nodes: frozenset[str] = frozenset()
    comment_prefixes: tuple[str, ...] = ("//",)
    collapse_bodies: bool = True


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


PYTHON_PROFILE = GrammarProfile(
    profile_name="python",
    function_nodes=frozenset({"function_definition", "async_function_definition"}),
    container_nodes=frozenset({"class_definition", "decorated_definition"}),
    import_nodes=frozenset({"import_statement", "import_from_statement"}),
    call_nodes=frozenset({"call"}),
    decorator_nodes=frozenset({"decorator"}),
    comment_prefixes=("#",),
)

JS_TS_PROFILE = GrammarProfile(
    profile_name="js_ts",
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
        }
    ),
    interface_nodes=frozenset({"interface_declaration", "type_alias_declaration"}),
    enum_nodes=frozenset({"enum_declaration"}),
    import_nodes=frozenset({"import_statement", "export_statement"}),
    call_nodes=frozenset({"call_expression", "new_expression"}),
    decorator_nodes=frozenset({"decorator"}),
    comment_prefixes=("//", "/*"),
)

C_CPP_PROFILE = GrammarProfile(
    profile_name="c_cpp",
    function_nodes=frozenset({"function_definition", "method_definition", "method_declaration"}),
    container_nodes=frozenset(
        {
            "class_specifier",
            "namespace_definition",
            "class_interface",
            "class_implementation",
        }
    ),
    struct_nodes=frozenset({"struct_specifier", "union_specifier"}),
    enum_nodes=frozenset({"enum_specifier"}),
    import_nodes=frozenset({"preproc_include", "import_declaration"}),
    call_nodes=frozenset({"call_expression", "message_expression"}),
    name_fields=frozenset({"name", "declarator"}),
    comment_prefixes=("//", "/*"),
)

JVM_CSHARP_PROFILE = GrammarProfile(
    profile_name="jvm_csharp",
    function_nodes=frozenset(
        {
            "method_declaration",
            "constructor_declaration",
            "function_declaration",
            "local_function_statement",
            "getter",
            "setter",
        }
    ),
    container_nodes=frozenset(
        {
            "class_declaration",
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
        {"import_declaration", "using_directive", "import_header", "package_declaration"}
    ),
    call_nodes=frozenset(
        {
            "method_invocation",
            "invocation_expression",
            "call_expression",
            "object_creation_expression",
        }
    ),
    decorator_nodes=frozenset({"annotation", "marker_annotation", "attribute_list"}),
    comment_prefixes=("//", "/*"),
)

GO_PROFILE = GrammarProfile(
    profile_name="go",
    function_nodes=frozenset({"function_declaration", "method_declaration", "func_literal"}),
    container_nodes=frozenset({"type_declaration", "type_spec"}),
    interface_nodes=frozenset({"interface_type"}),
    struct_nodes=frozenset({"struct_type"}),
    import_nodes=frozenset({"import_declaration", "import_spec"}),
    call_nodes=frozenset({"call_expression"}),
    comment_prefixes=("//", "/*"),
)

RUST_SYSTEMS_PROFILE = GrammarProfile(
    profile_name="rust_systems",
    function_nodes=frozenset(
        {
            "function_item",
            "function_signature_item",
            "function_definition",
            "fn_decl",
            "function_declaration",
            "macro_definition",
        }
    ),
    container_nodes=frozenset(
        {"impl_item", "mod_item", "contract_declaration", "library_declaration"}
    ),
    interface_nodes=frozenset({"trait_item", "interface_declaration"}),
    struct_nodes=frozenset({"struct_item", "struct_declaration", "type_item"}),
    enum_nodes=frozenset({"enum_item", "enum_declaration"}),
    import_nodes=frozenset({"use_declaration", "import_directive", "extern_crate_declaration"}),
    call_nodes=frozenset({"call_expression", "macro_invocation"}),
    decorator_nodes=frozenset({"attribute_item", "inner_attribute_item"}),
    comment_prefixes=("//", "/*"),
)

SWIFT_PROFILE = GrammarProfile(
    profile_name="swift",
    function_nodes=frozenset(
        {"function_declaration", "init_declaration", "deinit_declaration", "subscript_declaration"}
    ),
    container_nodes=frozenset({"class_declaration", "extension_declaration", "actor_declaration"}),
    interface_nodes=frozenset({"protocol_declaration"}),
    struct_nodes=frozenset({"struct_declaration"}),
    enum_nodes=frozenset({"enum_declaration"}),
    import_nodes=frozenset({"import_declaration"}),
    call_nodes=frozenset({"call_expression"}),
    decorator_nodes=frozenset({"attribute"}),
    comment_prefixes=("//", "/*"),
)

SCRIPTING_PROFILE = GrammarProfile(
    profile_name="scripting",
    function_nodes=frozenset(
        {
            "method",
            "singleton_method",
            "function_definition",
            "method_declaration",
            "function_declaration",
            "function_statement",
            "subroutine_declaration_statement",
            "proc_declaration",
            "func_declaration",
            "function_item",
        }
    ),
    container_nodes=frozenset(
        {
            "class",
            "module",
            "singleton_class",
            "class_declaration",
            "namespace_definition",
            "module_definition",
        }
    ),
    interface_nodes=frozenset({"interface_declaration", "trait_declaration"}),
    struct_nodes=frozenset({"struct_definition", "struct_declaration"}),
    enum_nodes=frozenset({"enum_declaration"}),
    import_nodes=frozenset(
        {
            "namespace_use_declaration",
            "require_expression",
            "use_statement",
            "using_statement",
            "import_statement",
        }
    ),
    call_nodes=frozenset(
        {"call", "function_call", "function_call_expression", "member_call_expression", "command"}
    ),
    comment_prefixes=("#", "//", "--"),
)

SHELL_BUILD_PROFILE = GrammarProfile(
    profile_name="shell_build",
    function_nodes=frozenset(
        {
            "function_definition",
            "function_statement",
            "rule",
            "target",
            "recipe_definition",
            "macro_definition",
        }
    ),
    container_nodes=frozenset({"namespace", "command_definition"}),
    import_nodes=frozenset({"include_directive", "source_command"}),
    call_nodes=frozenset({"command", "command_invocation", "normal_command"}),
    comment_prefixes=("#",),
)

FUNCTIONAL_PROFILE = GrammarProfile(
    profile_name="functional",
    function_nodes=frozenset(
        {
            "function",
            "value_definition",
            "let_binding",
            "value_declaration",
            "fun_clause",
            "function_declaration",
            "function_definition",
            "def",
        }
    ),
    container_nodes=frozenset({"module", "module_definition", "structure", "namespace"}),
    interface_nodes=frozenset({"class", "type_class_declaration", "signature", "protocol"}),
    struct_nodes=frozenset({"data_type", "record_type", "type_definition", "newtype"}),
    import_nodes=frozenset({"import", "open_module", "require_declaration"}),
    call_nodes=frozenset({"application", "function_call", "call"}),
    body_fields=frozenset({"body", "match", "expression"}),
    comment_prefixes=("--", "(*", ";", "%", "#"),
)

SQL_QUERY_PROFILE = GrammarProfile(
    profile_name="sql_query",
    function_nodes=frozenset(
        {"create_function", "create_procedure", "operation_definition", "field_definition", "rule"}
    ),
    container_nodes=frozenset(
        {
            "create_table",
            "create_view",
            "create_index",
            "object_type_definition",
            "schema_definition",
            "package",
        }
    ),
    interface_nodes=frozenset({"interface_type_definition", "input_object_type_definition"}),
    enum_nodes=frozenset({"enum_type_definition"}),
    import_nodes=frozenset({"import"}),
    call_nodes=frozenset({"invocation", "function_call"}),
    body_fields=frozenset({"body", "block"}),
    comment_prefixes=("--", "#", "/*"),
)

IDL_SCHEMA_PROFILE = GrammarProfile(
    profile_name="idl_schema",
    function_nodes=frozenset({"rpc", "service_method", "function_declaration"}),
    container_nodes=frozenset({"service", "model_declaration", "namespace", "package"}),
    struct_nodes=frozenset({"message", "struct", "type_declaration"}),
    enum_nodes=frozenset({"enum", "enum_declaration"}),
    import_nodes=frozenset({"import", "include"}),
    comment_prefixes=("//", "#"),
)

HDL_SCIENTIFIC_PROFILE = GrammarProfile(
    profile_name="hdl_scientific",
    function_nodes=frozenset(
        {"function_declaration", "task_declaration", "subroutine", "function", "subprogram_body"}
    ),
    container_nodes=frozenset(
        {
            "module_declaration",
            "program",
            "architecture_body",
            "entity_declaration",
            "package_declaration",
        }
    ),
    struct_nodes=frozenset({"struct_specifier", "record_type_definition"}),
    enum_nodes=frozenset({"enum_specifier", "enumeration_type_definition"}),
    import_nodes=frozenset({"include_compiler_directive", "use_clause", "use_statement"}),
    call_nodes=frozenset({"call_expression", "subroutine_call", "function_call"}),
    comment_prefixes=("//", "--", "%", "!"),
)

CONFIG_MARKUP_PROFILE = GrammarProfile(
    profile_name="config_markup",
    function_nodes=frozenset({"block", "mixin_statement", "ruleset", "rule_set", "atx_heading"}),
    container_nodes=frozenset(
        {"document", "table", "pair", "object", "element", "section", "block_mapping_pair"}
    ),
    import_nodes=frozenset({"import_statement", "at_rule", "from_instruction"}),
    body_fields=frozenset({"body", "value", "block"}),
    name_fields=frozenset({"name", "key", "tag_name"}),
    comment_prefixes=("#", "//", "<!--", "/*"),
    collapse_bodies=False,
)
