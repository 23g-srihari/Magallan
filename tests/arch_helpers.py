"""Pure AST helper routines backing tests/test_architecture_rules.py."""

import ast
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE_ROOT = PROJECT_ROOT / "src" / "magallan"
TESTS_ROOT = PROJECT_ROOT / "tests"

MAX_DOCSTRING_LINES = 5
MAX_TEST_DOCSTRING_LINES = 2
BANNED_DOCSTRING_TAGS = ("WHAT:", "WHY:", "RETURNS:")


def collect_source_files() -> list[Path]:
    return sorted(SOURCE_ROOT.rglob("*.py"))


def collect_test_files() -> list[Path]:
    return sorted(TESTS_ROOT.rglob("*.py"))


def parse_module(file_path: Path) -> ast.Module:
    return ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))


def count_statements(body_nodes: list[ast.stmt]) -> int:
    statement_count = 0
    for statement in body_nodes:
        statement_count += 1
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for child_field in ("body", "orelse", "finalbody"):
            nested = getattr(statement, child_field, None)
            if isinstance(nested, list):
                statement_count += count_statements(nested)
        if isinstance(statement, ast.Try):
            for handler in statement.handlers:
                statement_count += count_statements(handler.body)
    return statement_count


def parameter_count(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    positional = [*func_node.args.posonlyargs, *func_node.args.args]
    if positional and positional[0].arg in {"self", "cls"}:
        positional = positional[1:]
    extra_star = int(func_node.args.vararg is not None) + int(func_node.args.kwarg is not None)
    return len(positional) + len(func_node.args.kwonlyargs) + extra_star


def has_validator_decorator(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for decorator in func_node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Name) and target.id in {"field_validator", "model_validator"}:
            return True
    return False


def collect_imported_roots(tree: ast.Module) -> set[str]:
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".")[0])
    return imported_roots


def extract_distribution_name(requirement_spec: str) -> str:
    stripped = requirement_spec.split(";", maxsplit=1)[0].strip()
    match = re.match(r"^[A-Za-z0-9._-]+", stripped)
    assert match is not None
    return match.group(0).lower().replace("_", "-")


def is_language_or_profile_branch(node: ast.Compare) -> bool:
    has_target_attr = any(
        isinstance(side, ast.Attribute) and side.attr in {"profile_name", "language"}
        for side in (node.left, *node.comparators)
    )
    if not has_target_attr:
        return False
    if any(isinstance(op, (ast.Eq, ast.NotEq)) for op in node.ops):
        return True
    return any(
        isinstance(child, ast.Constant) and isinstance(child.value, str)
        for side in (node.left, *node.comparators)
        for child in ast.walk(side)
    )


def _check_doc_node(file_path: Path, doc_text: str | None, max_lines: int, label: str) -> list[str]:
    if not doc_text:
        return []
    violations: list[str] = []
    if len(doc_text.splitlines()) > max_lines:
        violations.append(f"{file_path.name}:{label} docstring > {max_lines} lines")
    for banned_tag in BANNED_DOCSTRING_TAGS:
        if banned_tag in doc_text:
            violations.append(f"{file_path.name}:{label} contains {banned_tag}")
    return violations


def collect_source_docstring_violations() -> list[str]:
    violations: list[str] = []
    doc_nodes = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for file_path in collect_source_files():
        tree = parse_module(file_path)
        module_doc = ast.get_docstring(tree)
        if not module_doc or len(module_doc.splitlines()) != 1:
            violations.append(f"{file_path.relative_to(PROJECT_ROOT)} missing 1-line module doc")
        for node in ast.walk(tree):
            if isinstance(node, doc_nodes):
                node_label = getattr(node, "name", "module")
                violations.extend(
                    _check_doc_node(
                        file_path, ast.get_docstring(node), MAX_DOCSTRING_LINES, node_label
                    )
                )
    return violations


def collect_test_docstring_violations() -> list[str]:
    violations: list[str] = []
    for test_path in collect_test_files():
        test_tree = parse_module(test_path)
        for node in ast.walk(test_tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
                "test_"
            ):
                violations.extend(
                    _check_doc_node(
                        test_path, ast.get_docstring(node), MAX_TEST_DOCSTRING_LINES, node.name
                    )
                )
    return violations


def has_direct_self_call(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(child, ast.Call)
        and isinstance(child.func, ast.Name)
        and child.func.id == func_node.name
        for child in ast.walk(func_node)
    )


def collect_all_loaded_names() -> set[str]:
    loaded: set[str] = set()
    for path in (*collect_source_files(), *collect_test_files()):
        for node in ast.walk(parse_module(path)):
            if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load):
                loaded.add(node.id if isinstance(node, ast.Name) else node.attr)
    return loaded
