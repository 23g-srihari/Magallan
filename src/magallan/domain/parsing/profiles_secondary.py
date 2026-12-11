"""Secondary grammar family profiles for shell, ML, Lisp, query, IDL, HDL, and markup."""

from magallan.domain.parsing.profile_models import GrammarProfile

SHELL_BUILD_PROFILE = GrammarProfile(
    profile_name="shell_build",
    function_nodes=frozenset(
        {
            "function_definition",
            "function_def",
            "func_def",
            "function_statement",
            "rule",
            "target",
            "recipe",
            "recipe_definition",
            "macro_definition",
            "build",
        }
    ),
    container_nodes=frozenset({"namespace", "command_definition"}),
    import_nodes=frozenset({"include_directive", "include", "source_command", "from_instruction"}),
    call_nodes=frozenset({"command", "command_invocation", "normal_command", "func_call"}),
    comment_prefixes=("#",),
)

ML_ALGEBRAIC_PROFILE = GrammarProfile(
    profile_name="ml_algebraic",
    function_nodes=frozenset(
        {
            "function",
            "value_definition",
            "value_declaration",
            "fun_clause",
            "fun_decl",
            "function_or_value_defn",
            "function_declaration",
            "function_definition",
        }
    ),
    container_nodes=frozenset(
        {
            "module",
            "module_declaration",
            "module_definition",
            "named_module",
            "module_attribute",
            "structure",
            "namespace",
        }
    ),
    interface_nodes=frozenset(
        {"class", "type_class_declaration", "module_type_definition", "protocol"}
    ),
    struct_nodes=frozenset(
        {"data", "data_type", "record_type", "type_definition", "type_alias_declaration", "newtype"}
    ),
    import_nodes=frozenset(
        {"import", "import_clause", "import_decl", "open_module", "require_declaration"}
    ),
    call_nodes=frozenset({"application", "application_expression", "function_call", "call"}),
    body_fields=frozenset({"body", "match", "expression"}),
    comment_prefixes=("--", "(*", "%", "#"),
    call_def_keywords=frozenset({"def", "defp", "defmacro"}),
    call_container_keywords=frozenset({"defmodule", "defprotocol"}),
    call_import_keywords=frozenset({"import", "alias", "use", "require"}),
)

SEXP_LISP_PROFILE = GrammarProfile(
    profile_name="sexp_lisp",
    function_nodes=frozenset(
        {"defun", "fn", "extra_defs", "module_field_func", "function_definition"}
    ),
    container_nodes=frozenset({"module"}),
    name_fields=frozenset({"name", "identifier", "function_name"}),
    call_nodes=frozenset({"list_lit", "list", "tuple"}),
    comment_prefixes=(";",),
    sexp_def_keywords=frozenset({"defn", "defn-", "define", "defun", "defmacro", "fn"}),
    sexp_container_keywords=frozenset({"ns", "module", "defmodule"}),
    sexp_import_keywords=frozenset({"require", "import", "use"}),
)

QUERY_POLICY_PROFILE = GrammarProfile(
    profile_name="query_policy",
    function_nodes=frozenset(
        {"create_function", "create_procedure", "operation_definition", "select_query", "rule"}
    ),
    container_nodes=frozenset({"object_type_definition", "schema_definition", "module"}),
    section_nodes=frozenset({"create_table", "create_view", "create_index"}),
    interface_nodes=frozenset({"interface_type_definition", "input_object_type_definition"}),
    enum_nodes=frozenset({"enum_type_definition"}),
    import_nodes=frozenset({"import", "prefix_declaration"}),
    call_nodes=frozenset({"invocation", "function_call", "call", "expr_call"}),
    body_fields=frozenset({"body", "block", "rule_body"}),
    comment_prefixes=("--", "#", "/*"),
)

SCHEMA_IDL_PROFILE = GrammarProfile(
    profile_name="schema_idl",
    function_nodes=frozenset({"rpc", "service_method", "function_declaration"}),
    container_nodes=frozenset(
        {
            "service",
            "service_definition",
            "model_block",
            "model_declaration",
            "namespace",
            "namespace_declaration",
            "namespace_statement",
            "package",
            "module",
        }
    ),
    interface_nodes=frozenset({"interface"}),
    struct_nodes=frozenset(
        {
            "message",
            "struct",
            "struct_definition",
            "structure_statement",
            "type_declaration",
            "shape_statement",
        }
    ),
    enum_nodes=frozenset({"enum", "enum_block", "enum_declaration", "enum_definition"}),
    import_nodes=frozenset(
        {"import", "include", "include_statement", "using_directive", "use_statement"}
    ),
    comment_prefixes=("//", "#"),
)

HDL_SCIENTIFIC_PROFILE = GrammarProfile(
    profile_name="hdl_scientific",
    function_nodes=frozenset(
        {
            "function_declaration",
            "function_definition",
            "task_declaration",
            "subroutine",
            "function",
            "function_body",
            "subprogram_declaration",
            "subprogram_body",
            "declProc",
            "fn_define",
        }
    ),
    container_nodes=frozenset(
        {
            "module_declaration",
            "module",
            "program",
            "architecture_body",
            "entity_declaration",
            "package_declaration",
            "package_body",
            "class_declaration",
            "unit",
            "declClass",
        }
    ),
    interface_nodes=frozenset({"interface_declaration"}),
    struct_nodes=frozenset({"record_type_definition", "declType"}),
    enum_nodes=frozenset({"enumeration_type_definition"}),
    import_nodes=frozenset(
        {"include_compiler_directive", "use_clause", "use_statement", "with_clause", "declUses"}
    ),
    call_nodes=frozenset(
        {"call_expression", "subroutine_call", "function_call", "instruction_call", "tf_call"}
    ),
    inherit_nodes=frozenset({"parent", "class_type"}),
    comment_prefixes=("//", "--", "!", "%", ";"),
)

MARKUP_CONFIG_PROFILE = GrammarProfile(
    profile_name="markup_config",
    function_nodes=frozenset({"mixin_statement"}),
    heading_nodes=frozenset({"atx_heading"}),
    rule_nodes=frozenset({"ruleset", "rule_set"}),
    section_nodes=frozenset({"section", "table"}),
    key_nodes=frozenset({"block_mapping_pair", "pair"}),
    container_nodes=frozenset(
        {
            "block",
            "resource_declaration",
            "class_definition",
            "frontmatter",
            "script_element",
            "template_element",
            "style_element",
        }
    ),
    import_nodes=frozenset(
        {
            "import_statement",
            "import_declaration",
            "at_rule",
            "package_include",
            "include_statement",
        }
    ),
    body_fields=frozenset({"body", "value", "block"}),
    name_fields=frozenset({"name", "key", "tag_name"}),
    comment_prefixes=("#", "//", "<!--", "/*"),
    collapse_bodies=False,
)
