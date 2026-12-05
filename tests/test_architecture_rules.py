"""Machine-enforced architectural and code quality checks for CodePack."""

import ast
import tomllib

from tests.arch_helpers import (
    PROJECT_ROOT,
    SOURCE_ROOT,
    collect_all_loaded_names,
    collect_imported_roots,
    collect_source_docstring_violations,
    collect_source_files,
    collect_test_docstring_violations,
    collect_test_files,
    count_statements,
    extract_distribution_name,
    has_direct_self_call,
    has_validator_decorator,
    is_language_or_profile_branch,
    parameter_count,
    parse_module,
)

PYPROJECT_PATH = PROJECT_ROOT / "pyproject.toml"
GITIGNORE_PATH = PROJECT_ROOT / ".gitignore"

MAX_LINES_PER_FILE = 350
MAX_STATEMENTS_PER_FUNCTION = 30
MAX_PARAMETERS_PER_FUNCTION = 5

VAGUE_IDENTIFIER_NAMES = frozenset({"data", "item", "res", "temp", "obj", "val", "info", "params"})
FORBIDDEN_DOMAIN_IMPORTS = frozenset(
    {
        "sqlite3",
        "sqlite_vec",
        "fastembed",
        "flashrank",
        "onnxruntime",
        "tree_sitter",
        "tree_sitter_language_pack",
        "tiktoken",
        "mcp",
        "watchfiles",
        "httpx",
        "requests",
    }
)
DISTRIBUTION_TO_MODULE = {
    "pydantic": "pydantic",
    "sqlite-vec": "sqlite_vec",
    "tree-sitter": "tree_sitter",
    "tree-sitter-language-pack": "tree_sitter_language_pack",
}


def test_source_and_test_files_stay_under_max_line_limit() -> None:
    """Enforce max 350 lines across source and test files -> expect zero violations."""
    violations: list[str] = []
    for file_path in (*collect_source_files(), *collect_test_files()):
        line_count = len(file_path.read_text(encoding="utf-8").splitlines())
        if line_count > MAX_LINES_PER_FILE:
            violations.append(f"{file_path.relative_to(PROJECT_ROOT)}: {line_count} lines")
    assert not violations, f"Files exceed {MAX_LINES_PER_FILE} lines: {violations}"


def test_functions_stay_under_statement_and_parameter_limits() -> None:
    """Enforce function statement and parameter budgets -> expect zero violations."""
    violations: list[str] = []
    for file_path in collect_source_files():
        tree = parse_module(file_path)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                stmt_total = count_statements(node.body)
                param_total = parameter_count(node)
                if stmt_total > MAX_STATEMENTS_PER_FUNCTION:
                    violations.append(f"{file_path.name}:{node.name} has {stmt_total} statements")
                if param_total > MAX_PARAMETERS_PER_FUNCTION:
                    violations.append(f"{file_path.name}:{node.name} has {param_total} params")
    assert not violations, f"Function complexity violations: {violations}"


def test_docstrings_follow_length_and_zero_tag_rules() -> None:
    """Enforce concise module/function docstrings without WHAT/WHY/RETURNS -> pass."""
    violations = collect_source_docstring_violations() + collect_test_docstring_violations()
    assert not violations, f"Docstring rule violations: {violations}"


def test_domain_and_ports_forbid_infrastructure_imports() -> None:
    """Enforce hexagonal architecture imports in domain and ports -> expect zero leaks."""
    violations: list[str] = []
    protected_dirs = (SOURCE_ROOT / "domain", SOURCE_ROOT / "ports")
    for protected_dir in protected_dirs:
        if not protected_dir.exists():
            continue
        for file_path in sorted(protected_dir.rglob("*.py")):
            imported = collect_imported_roots(parse_module(file_path))
            disallowed = sorted(imported & FORBIDDEN_DOMAIN_IMPORTS)
            if disallowed:
                violations.append(f"{file_path.relative_to(PROJECT_ROOT)}: {disallowed}")
    assert not violations, f"Hexagonal boundary violations: {violations}"


def test_ports_contain_only_pure_protocols() -> None:
    """Ensure ports modules define only Protocol interfaces without concrete models -> pass."""
    violations: list[str] = []
    ports_dir = SOURCE_ROOT / "ports"
    for file_path in sorted(ports_dir.rglob("*.py")):
        tree = parse_module(file_path)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                base_names = {
                    base.id if isinstance(base, ast.Name) else getattr(base, "attr", "")
                    for base in node.bases
                }
                if "Protocol" not in base_names:
                    violations.append(f"{file_path.name}:{node.name} is not a Protocol")
    assert not violations, f"Concrete classes inside ports/: {violations}"


def test_parsing_is_iterative_and_uses_no_cached_mutable_parsers() -> None:
    """Forbid self-recursion in adapters/parsing and @cache parser singletons -> zero issues."""
    parsing_dir = SOURCE_ROOT / "adapters" / "parsing"
    violations: list[str] = []
    for file_path in sorted(parsing_dir.rglob("*.py")):
        tree = parse_module(file_path)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if has_direct_self_call(node):
                    violations.append(f"{file_path.name}:{node.name} self-recurses")
                for dec in node.decorator_list:
                    dec_name = dec.id if isinstance(dec, ast.Name) else getattr(dec, "func", None)
                    label = getattr(dec_name, "id", dec_name)
                    if label in {"cache", "lru_cache"} and "parser" in node.name:
                        violations.append(f"{file_path.name}:{node.name} caches mutable Parser")
    assert not violations, f"Parser safety rule violations: {violations}"


def test_parsing_has_no_hardcoded_language_branches_or_domain_ext_defaults() -> None:
    """Enforce declarative profile design without .language/.profile_name checks or .py defaults."""
    target_dirs = (SOURCE_ROOT / "adapters" / "parsing", SOURCE_ROOT / "domain")
    violations: list[str] = []
    for target_dir in target_dirs:
        for file_path in sorted(target_dir.rglob("*.py")):
            tree = parse_module(file_path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Compare) and is_language_or_profile_branch(node):
                    violations.append(f"{file_path.name}:{node.lineno} branches on lang/profile")
                if (
                    file_path.name == "dependencies.py"
                    and isinstance(node, ast.Constant)
                    and node.value == ".py"
                ):
                    violations.append(f"{file_path.name}:{node.lineno} hardcodes '.py' default")
    assert not violations, f"Hardcoded language assumptions found: {violations}"


def test_no_dead_private_functions_or_unused_constants_in_source() -> None:
    """Detect unused private functions and zero-use constants across source -> zero dead code."""
    loaded_names = collect_all_loaded_names()
    violations: list[str] = []
    for file_path in collect_source_files():
        tree = parse_module(file_path)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                is_private = node.name.startswith("_") and not node.name.startswith("__")
                if (
                    is_private
                    and not has_validator_decorator(node)
                    and node.name not in loaded_names
                ):
                    violations.append(f"{file_path.name}:{node.name}")
        for stmt in tree.body:
            targets = (
                [stmt.target] if isinstance(stmt, ast.AnnAssign) else getattr(stmt, "targets", [])
            )
            for target in targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id != "__all__"
                    and target.id not in loaded_names
                ):
                    violations.append(f"{file_path.name}:{target.id}")
    assert not violations, f"Unreferenced functions or constants: {violations}"


def test_no_phantom_runtime_dependencies() -> None:
    """Verify every dependency in pyproject.toml is actually imported -> expect zero."""
    pyproject = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    declared_specs: list[str] = pyproject["project"]["dependencies"]
    imported_modules: set[str] = set()
    for file_path in collect_source_files():
        imported_modules |= collect_imported_roots(parse_module(file_path))
    phantom_packages: list[str] = []
    for spec in declared_specs:
        dist_name = extract_distribution_name(spec)
        import_name = DISTRIBUTION_TO_MODULE.get(dist_name, dist_name.replace("-", "_"))
        if import_name not in imported_modules:
            phantom_packages.append(dist_name)
    assert not phantom_packages, f"Phantom dependencies in pyproject.toml: {phantom_packages}"


def test_no_vague_identifiers_in_source() -> None:
    """Block vague identifier names in assignments and parameters -> expect zero."""
    violations: list[str] = []
    for file_path in collect_source_files():
        tree = parse_module(file_path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                if node.id in VAGUE_IDENTIFIER_NAMES:
                    violations.append(f"{file_path.name}:{node.id}")
            elif isinstance(node, ast.arg) and node.arg in VAGUE_IDENTIFIER_NAMES:
                violations.append(f"{file_path.name}:{node.arg}")
    assert not violations, f"Vague identifier names found: {violations}"


def test_repo_hygiene_single_manifest_and_tracked_guardrails() -> None:
    """Verify pyproject-only dependencies, py.typed, and unignored guardrail tests -> pass."""
    assert not (PROJECT_ROOT / "requirements.txt").exists()
    assert not (PROJECT_ROOT / "requirements-dev.txt").exists()
    assert (SOURCE_ROOT / "py.typed").is_file()
    gitignore_lines = {
        line.strip()
        for line in GITIGNORE_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert "tests/test_architecture_rules.py" not in gitignore_lines
