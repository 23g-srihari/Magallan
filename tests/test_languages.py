"""Exhaustive tests for the 100+ language registry, grammar profiles, and CodeParser port."""

from collections.abc import MutableMapping
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from hashlib import sha256
from typing import cast

import pytest
from pydantic import ValidationError

from codepack.domain.contracts import (
    EdgeKind,
    FileSkeleton,
    ParsedFile,
    SymbolChunk,
    SymbolKind,
    build_symbol_id,
)
from codepack.domain.parsing import (
    ALL_LANGUAGE_SPECS,
    COMPOUND_EXTENSION_TO_LANGUAGE,
    EXTENSION_TO_LANGUAGE,
    FILENAME_TO_LANGUAGE,
    LANGUAGE_SPECS,
    SHEBANG_TO_LANGUAGE,
    GrammarProfile,
    detect_language,
    detect_language_spec,
    get_language_spec,
    supported_languages,
)
from codepack.ports import CodeParser


class _StubParser:
    def supported_languages(self) -> frozenset[str]:
        return supported_languages()

    def parse_file(
        self,
        file_path: str,
        source_bytes: bytes,
        indexed_at: datetime,
    ) -> ParsedFile:
        language = detect_language(file_path) or "unknown"
        file_hash = sha256(source_bytes).hexdigest()
        skeleton = FileSkeleton(
            file_path=file_path,
            language=language,
            file_hash=file_hash,
            skeleton_text="def ok(): ...",
            token_count=4,
            line_count=1,
            indexed_at=indexed_at,
        )
        return ParsedFile(file_skeleton=skeleton)


def test_registry_covers_at_least_100_unique_languages() -> None:
    """Verify catalog registers 100+ unique languages -> expect >=100 specs and consistent IDs."""
    language_ids = supported_languages()
    assert len(ALL_LANGUAGE_SPECS) >= 100
    assert len(language_ids) == len(ALL_LANGUAGE_SPECS)
    for spec in ALL_LANGUAGE_SPECS:
        assert spec.language == spec.language.strip().lower()
        assert spec.grammar_name.strip()
        assert spec.display_name.strip()
        assert get_language_spec(spec.language) is spec


def test_registry_lookup_maps_are_collision_free_and_read_only() -> None:
    """Verify lookup maps cover all specs and block writes -> expect exact counts and TypeError."""
    expected_ext_count = len(
        {
            ext.lower()
            for spec in ALL_LANGUAGE_SPECS
            for ext in spec.extensions
            if ext.count(".") == 1
        }
    )
    expected_compound_count = len(
        {
            ext.lower()
            for spec in ALL_LANGUAGE_SPECS
            for ext in spec.extensions
            if ext.count(".") > 1
        }
    )
    expected_filename_count = len(
        {name.lower() for spec in ALL_LANGUAGE_SPECS for name in spec.filenames}
    )
    expected_shebang_count = sum(len(spec.shebangs) for spec in ALL_LANGUAGE_SPECS)

    assert len(EXTENSION_TO_LANGUAGE) == expected_ext_count
    assert len(COMPOUND_EXTENSION_TO_LANGUAGE) == expected_compound_count
    assert len(FILENAME_TO_LANGUAGE) == expected_filename_count
    assert len(SHEBANG_TO_LANGUAGE) == expected_shebang_count

    for mapping_view in (
        LANGUAGE_SPECS,
        EXTENSION_TO_LANGUAGE,
        COMPOUND_EXTENSION_TO_LANGUAGE,
        FILENAME_TO_LANGUAGE,
        SHEBANG_TO_LANGUAGE,
    ):
        with pytest.raises(TypeError):
            cast(MutableMapping[str, object], mapping_view)["fake_key"] = "fake"


def test_grammar_profiles_and_specs_are_deterministic_and_frozen() -> None:
    """Verify profiles define exact AST sets and resist mutation -> expect FrozenInstanceError."""
    python_spec = get_language_spec("python")
    yaml_spec = get_language_spec("yaml")
    assert python_spec is not None
    assert yaml_spec is not None
    assert python_spec.profile.collapse_bodies is True
    assert yaml_spec.profile.collapse_bodies is False

    for spec in ALL_LANGUAGE_SPECS:
        assert isinstance(spec.profile, GrammarProfile)
        if spec.profile.collapse_bodies:
            assert spec.profile.function_nodes or spec.profile.container_nodes

    with pytest.raises(FrozenInstanceError):
        python_spec.grammar_name = "broken"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        python_spec.profile.collapse_bodies = False  # type: ignore[misc]


def test_code_parser_port_and_parsed_file_contract_validation() -> None:
    """Verify CodeParser runtime protocol and ParsedFile strict checks -> expect pass and error."""
    stub_parser = _StubParser()
    assert isinstance(stub_parser, CodeParser)

    indexed_at = datetime(2026, 12, 4, 8, 0, tzinfo=UTC)
    parsed = stub_parser.parse_file("src/auth/login.py", b"def login(): pass", indexed_at)
    assert parsed.file_skeleton.language == "python"
    assert parsed.parse_errors == 0
    assert parsed.is_partial is False

    symbol = SymbolChunk(
        symbol_id=build_symbol_id("src/auth/login.py", "login"),
        file_path="src/auth/login.py",
        language="python",
        kind=SymbolKind.FUNCTION,
        name="login",
        qualified_name="login",
        signature="def login() -> bool",
        body="def login() -> bool:\n    return True",
        start_line=1,
        end_line=2,
        content_hash=sha256(b"login").hexdigest(),
        token_count=10,
    )
    assert isinstance(symbol.kind, SymbolKind)
    assert EdgeKind.IMPORTS.value == "imports"

    with pytest.raises(ValidationError):
        ParsedFile(file_skeleton=parsed.file_skeleton, parse_errors=-1)
    with pytest.raises(ValidationError):
        ParsedFile(file_skeleton=parsed.file_skeleton, parse_errors=True)
    with pytest.raises(ValidationError):
        parsed.is_partial = True


@pytest.mark.parametrize(
    ("file_path", "expected_language"),
    [
        ("src\\auth\\service.py", "python"),
        ("SRC\\MAIN.PY", "python"),
        ("frontend/src/App.tsx", "tsx"),
        ("types/global.d.ts", "typescript"),
        ("types/module.d.mts", "typescript"),
        ("types/cjs.d.cts", "typescript"),
        ("cmd/server/main.go", "go"),
        ("crates/engine/src/lib.rs", "rust"),
        ("include/buffer.hpp", "cpp"),
        ("src/UserService.cs", "csharp"),
        ("app/MainActivity.kt", "kotlin"),
        ("ios/Sources/App.swift", "swift"),
        ("db/migrations/001_init.SQL", "sql"),
        ("api/schema.graphql", "graphql"),
        ("proto/events.proto", "proto"),
        ("infra/network.tf", "hcl"),
        ("deploy/values.YML", "yaml"),
        ("rtl/alu.sv", "systemverilog"),
        ("math/solver.f90", "fortran"),
        ("src/Main.hs", "haskell"),
        ("lib/worker.ex", "elixir"),
        ("scripts/deploy.ps1", "powershell"),
    ],
)
def test_detect_language_for_extensions_and_cross_platform_paths(
    file_path: str, expected_language: str
) -> None:
    """Detect language across Windows/POSIX paths, case variants, and compound suffixes -> match."""
    assert detect_language(file_path) == expected_language


@pytest.mark.parametrize(
    ("file_path", "expected_language"),
    [
        ("Makefile", "make"),
        ("build/GNUmakefile", "make"),
        ("CMakeLists.txt", "cmake"),
        ("CMAKELISTS.TXT", "cmake"),
        ("Justfile", "just"),
        ("Gemfile", "ruby"),
        ("gemfile", "ruby"),
        ("ci/Jenkinsfile", "groovy"),
        ("ci/JENKINSFILE", "groovy"),
        ("services/auth/go.mod", "gomod"),
        ("apps/api/BUILD.bazel", "starlark"),
        ("meson.build", "meson"),
        ("home/.bashrc", "bash"),
        (".zshrc", "bash"),
        ("Dockerfile", "dockerfile"),
        ("DOCKERFILE", "dockerfile"),
        ("docker\\Dockerfile.prod", "dockerfile"),
        ("Containerfile", "dockerfile"),
        ("Containerfile.alpine", "dockerfile"),
    ],
)
def test_detect_language_for_special_filenames_and_docker_variants(
    file_path: str, expected_language: str
) -> None:
    """Detect language from exact extensionless filenames and Docker variants -> expect match."""
    assert detect_language(file_path) == expected_language


@pytest.mark.parametrize(
    ("head_text", "expected_language"),
    [
        ("#!/usr/bin/python3\nprint('ok')\n", "python"),
        ("#!/usr/bin/env python3.14\n", "python"),
        ("#!/usr/bin/env -S NODE_ENV=prod node\n", "javascript"),
        ("\ufeff#!/usr/bin/env bash\necho hi\n", "bash"),
        ("#!C:\\Python314\\python3.exe\n", "python"),
        ("#!/usr/bin/env lua5.4\n", "lua"),
        ("#!/usr/bin/env pwsh\n", "powershell"),
        ("#!/usr/bin/env Rscript\n", "r"),
        ("#!/usr/local/bin/ruby\n", "ruby"),
    ],
)
def test_detect_language_via_shebang_env_flags_and_bom(
    head_text: str, expected_language: str
) -> None:
    """Classify extensionless scripts using BOM-aware shebangs and env flags -> expect match."""
    assert detect_language("bin/run_task", head_text=head_text) == expected_language


@pytest.mark.parametrize(
    ("secret_path", "head_text"),
    [
        (".env", ""),
        (".env.local", ""),
        ("deploy/.env.production", ""),
        ("secrets/.env.py", "SECRET=1\n"),
        (".env.sh", "#!/bin/bash\nAPI_KEY=xyz\n"),
        (".ENV", "#!/usr/bin/python3\n"),
    ],
)
def test_detect_language_blocks_secret_env_files(secret_path: str, head_text: str) -> None:
    """Test secret .env* files even with code suffixes or shebangs -> expect None always."""
    assert detect_language(secret_path, head_text=head_text) is None
    assert detect_language_spec(secret_path, head_text=head_text) is None


@pytest.mark.parametrize(
    ("invalid_path", "head_text"),
    [
        ("", ""),
        ("   ", "#!/usr/bin/python3"),
        ("src/auth/", "#!/usr/bin/python3"),
        ("src\\auth\\", "#!/usr/bin/python3"),
        (".", ""),
        ("..", ""),
        ("bad\x00file.py", ""),
        ("assets/logo.png", ""),
        ("yarnyarn.lock", ""),
        ("Cargo.lock", ""),
        ("notes.txt", ""),
        ("bin/no_exec", "#!\n"),
        ("bin/env_only", "#!/usr/bin/env -S\n"),
        ("bin/unknown_interp", "#!/usr/bin/unknown_runtime_xyz\n"),
    ],
)
def test_detect_language_rejects_invalid_paths_binaries_and_bad_shebangs(
    invalid_path: str, head_text: str
) -> None:
    """Reject empty, directory, NUL, lockfile, binary, and invalid shebang inputs -> expect None."""
    assert detect_language(invalid_path, head_text=head_text) is None


def test_get_language_spec_and_detect_language_spec_consistency() -> None:
    """Verify normalized language spec lookup and full spec resolution -> expect identical specs."""
    assert get_language_spec("  Python  ") is get_language_spec("python")
    assert get_language_spec("") is None
    assert get_language_spec("nonexistent_lang") is None

    resolved_spec = detect_language_spec("src/lib/cache.rs")
    assert resolved_spec is not None
    assert resolved_spec is get_language_spec("rust")
    assert resolved_spec.grammar_name == "rust"
