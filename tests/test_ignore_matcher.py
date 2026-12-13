"""Unit tests for 118-language ignore catalogs, .gitignore rules, and edge-case traps."""

from magallan.domain.indexing import (
    ECOSYSTEM_IGNORE_PROFILES,
    classify_file_redundancy,
    parse_ignore_lines,
    should_prune_directory,
)
from magallan.domain.parsing import supported_languages


def test_prunes_react_nextjs_angular_and_all_ecosystem_bloat_dirs() -> None:
    """Prune node_modules, .next, .angular, .venv, target, Pods, and .terraform cleanly."""
    always_noise = (
        "node_modules",
        "apps/web/.next",
        "apps/admin/.angular",
        "apps/web/.svelte-kit",
        "apps/web/.nuxt",
        "apps/web/.vite",
        ".nx",
        ".turbo",
        "backend/.venv",
        "backend/__pycache__",
        "rust-svc/target",
        "ios/Pods",
        "ios/DerivedData",
        "flutter/.dart_tool",
        "jvm/.gradle",
        "elixir/_build",
        "haskell/.stack-work",
        "infra/.terraform",
        "hdl/obj_dir",
        "cpp/cmake-build-debug",
        ".git",
        ".magallan",
    )
    for folder in always_noise:
        has_manifest = folder.endswith("target")
        pruned, _ = should_prune_directory(folder, has_adjacent_manifest=has_manifest)
        assert pruned is True, f"Expected directory {folder!r} to be pruned"


def test_context_output_dirs_prune_monorepos_but_protect_src_modules() -> None:
    """Prune apps/web/dist with manifest while preserving real source src/build/step.py."""
    pruned_root, _ = should_prune_directory("dist")
    pruned_mono, _ = should_prune_directory("apps/web/dist", has_adjacent_manifest=True)
    kept_src, _ = should_prune_directory("src/my_pkg/build", has_adjacent_manifest=False)
    kept_lib, _ = should_prune_directory("lib/out", has_adjacent_manifest=False)

    assert pruned_root is True
    assert pruned_mono is True
    assert kept_src is False
    assert kept_lib is False


def test_redundant_lockfiles_minified_assets_and_secrets_are_blocked() -> None:
    """Reject lockfiles, minified bundles, source maps, binaries, and .env* secrets."""
    blocked_redundant = (
        "package-lock.json",
        "apps/web/yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "uv.lock",
        "Cargo.lock",
        "go.sum",
        "Podfile.lock",
        "pubspec.lock",
        "flake.lock",
        "static/app.min.js",
        "static/styles.min.css",
        "dist/main.bundle.js",
        "static/app.js.map",
        "tsconfig.tsbuildinfo",
        "static/123.hot-update.js",
        "lib/native.so.1.2",
        "assets/icon.svg",
        "build/main.pyc",
        "out/app.wasm",
    )
    for rel_path in blocked_redundant:
        assert classify_file_redundancy(rel_path) == "redundant", rel_path

    for secret_path in (".env", ".env.local", "certs/dev.pem", "keys/id.key", "my_secrets.json"):
        assert classify_file_redundancy(secret_path) == "secret", secret_path

    for kept_path in ("package.json", "tsconfig.json", "pyproject.toml", "src/app.tsx"):
        assert classify_file_redundancy(kept_path) is None, kept_path


def test_gitignore_nested_scopes_negations_bom_crlf_and_globstars() -> None:
    """Evaluate nested .gitignore scopes, !negation, BOM/CRLF, comments, and ** globs."""
    root_rules = parse_ignore_lines(
        "\ufeff# comment\r\n"
        r"\#keep_literal.py" + "\r\n"
        "*.gen.py\r\n"
        "!important.gen.py\r\n"
        "/root_only.py\r\n"
        "**/generated/**\r\n"
        "secrets_override/\r\n"
    )
    nested_rules = parse_ignore_lines("*.mock.ts\n!keep.mock.ts\n", scope_dir="apps/web")
    rules = (*root_rules, *nested_rules)

    assert classify_file_redundancy("debug.gen.py", rules=rules) == "ignore"
    assert classify_file_redundancy("important.gen.py", rules=rules) is None
    assert classify_file_redundancy("root_only.py", rules=rules) == "ignore"
    assert classify_file_redundancy("src/root_only.py", rules=rules) is None
    assert classify_file_redundancy("src/generated/api.ts", rules=rules) == "ignore"
    assert classify_file_redundancy("#keep_literal.py", rules=rules) == "ignore"
    assert classify_file_redundancy("apps/web/a.mock.ts", rules=rules) == "ignore"
    assert classify_file_redundancy("apps/web/keep.mock.ts", rules=rules) is None
    assert classify_file_redundancy("apps/api/a.mock.ts", rules=rules) is None


def test_secrets_never_unlock_even_if_negated_in_ignore_file() -> None:
    """Keep .env* and *.key hard-blocked even when !.env is explicitly negated."""
    rules = parse_ignore_lines("!.env\n!*.key\n!package-lock.json\n")
    assert classify_file_redundancy(".env", rules=rules) == "secret"
    assert classify_file_redundancy("private.key", rules=rules) == "secret"
    assert classify_file_redundancy("package-lock.json", rules=rules) == "redundant"


def test_ecosystem_profiles_cover_exact_118_languages_without_gaps() -> None:
    """Verify ECOSYSTEM_IGNORE_PROFILES partition all 118 languages with zero gaps or overlap."""
    seen: list[str] = []
    for profile in ECOSYSTEM_IGNORE_PROFILES:
        seen.extend(profile.languages)
    assert len(seen) == len(set(seen))
    assert set(seen) == supported_languages()
    assert len(seen) == 118
