"""Filesystem integration tests for SafeWorkspaceScanner across edge cases and traps."""

import os
from pathlib import Path

import pytest

from magallan.adapters.filesystem import SafeWorkspaceScanner
from magallan.config import StorageError, load_settings
from magallan.domain.parsing import ALL_LANGUAGE_SPECS, LanguageSpec


def _write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def test_scanner_prunes_react_nextjs_angular_bloat_keeps_real_code(tmp_path: Path) -> None:
    """Skip node_modules, .next, .angular, lockfiles, and maps while keeping real source."""
    _write(tmp_path / "package.json", '{"name": "web"}\n')
    _write(tmp_path / "package-lock.json", "{}\n")
    _write(tmp_path / "src/App.tsx", "export function App() { return null; }\n")
    _write(tmp_path / "src/main.min.js", "console.log(1);")
    _write(tmp_path / "src/main.js.map", "{}")
    _write(tmp_path / "apps/web/package.json", "{}\n")
    _write(tmp_path / "apps/web/dist/bundle.js", "var x=1;")
    _write(tmp_path / "apps/web/.next/server/chunks/1.js", "module.exports={};")
    _write(tmp_path / "apps/admin/.angular/cache/17.0/babel.json", "{}")
    for idx in range(30):
        _write(tmp_path / f"node_modules/pkg_{idx}/index.js", "export const x = 1;\n")
    _write(tmp_path / "src/build/step.py", "def build_step() -> int:\n    return 1\n")

    result = SafeWorkspaceScanner(tmp_path).scan()
    paths = [candidate.relative_path for candidate in result.candidates]

    assert paths == ["apps/web/package.json", "package.json", "src/App.tsx", "src/build/step.py"]
    assert result.stats.pruned_dirs >= 4
    assert result.stats.kept_files == 4


def test_scanner_handles_shebangs_disambiguation_zero_byte_binary_and_size_cap(
    tmp_path: Path,
) -> None:
    """Detect shebangs and .h/.m/.v disambiguation while skipping binary and >max_file_bytes."""
    settings = load_settings({"max_file_bytes": 1024})
    _write(tmp_path / "scripts/deploy", "#!/usr/bin/env python3\nprint('ok')\n")
    _write(tmp_path / "scripts/plain_note", "just plain text without shebang\n")
    _write(tmp_path / "include/widget.h", "#include <vector>\nclass Widget {};\n")
    _write(tmp_path / "src/__init__.py", "")
    _write(tmp_path / "src/corrupt.py", b"def bad():\x00\xff\xfe")
    _write(tmp_path / "src/huge.py", "x = 1\n" * 400)
    _write(tmp_path / "assets/photo.png", b"\x89PNG\r\n\x1a\n")
    _write(tmp_path / ".env.production", "API_KEY=secret\n")

    result = SafeWorkspaceScanner(tmp_path, settings=settings).scan()
    by_path = {candidate.relative_path: candidate.language for candidate in result.candidates}

    assert by_path == {
        "include/widget.h": "cpp",
        "scripts/deploy": "python",
        "src/__init__.py": "python",
    }
    assert result.stats.skipped_binary == 1
    assert result.stats.skipped_too_large == 1
    assert result.stats.skipped_secret == 1
    assert result.stats.skipped_unsupported == 2


def test_scanner_respects_gitignore_magallanignore_and_unicode_paths(tmp_path: Path) -> None:
    """Apply .gitignore, .magallanignore overrides, and normalize spaces/Unicode paths."""
    _write(tmp_path / ".gitignore", "*.tmp.py\ndata_dump/\n")
    _write(tmp_path / ".magallanignore", "custom_skip/\n")
    _write(tmp_path / "src/café module/handler.py", "def ok() -> None:\n    pass\n")
    _write(tmp_path / "src/skip.tmp.py", "x = 1\n")
    _write(tmp_path / "data_dump/seed.sql", "INSERT INTO t VALUES (1);\n")
    _write(tmp_path / "custom_skip/noise.py", "x = 1\n")

    result = SafeWorkspaceScanner(tmp_path).scan()
    paths = [candidate.relative_path for candidate in result.candidates]

    assert paths == ["src/café module/handler.py"]
    assert result.stats.skipped_ignored >= 1
    assert result.stats.pruned_dirs >= 2


def test_scanner_blocks_symlinks_and_missing_root(tmp_path: Path) -> None:
    """Reject missing workspace_root and skip symlinks pointing inside or outside repo."""
    with pytest.raises(StorageError, match="does not exist"):
        SafeWorkspaceScanner(tmp_path / "missing_dir").scan()

    outside_file = tmp_path / "outside_secret.py"
    _write(outside_file, "SECRET = 'nope'\n")
    repo = tmp_path / "repo"
    _write(repo / "real.py", "x = 1\n")

    try:
        os.symlink(outside_file, repo / "escaped.py")
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this Windows host")

    result = SafeWorkspaceScanner(repo).scan()
    paths = [candidate.relative_path for candidate in result.candidates]
    assert paths == ["real.py"]
    assert result.stats.skipped_symlink == 1


def _sample_header_for_spec(spec: LanguageSpec) -> str:
    if spec.language == "objc":
        return "@interface Sample\n@end\n"
    if spec.language == "v":
        return "module main\npub fn run() {}\n"
    if spec.language == "cpp":
        return "namespace app { class Core {}; }\n"
    return "// sample\n"


def test_scanner_keeps_all_118_languages_while_dropping_all_bloat(tmp_path: Path) -> None:
    """Verify all 118 languages are kept while ecosystem noise folders and secrets drop."""
    for idx, spec in enumerate(ALL_LANGUAGE_SPECS):
        rel = (
            f"src/lang_{idx}{spec.extensions[0]}"
            if spec.extensions
            else f"svc_{idx}/{spec.filenames[0]}"
        )
        _write(tmp_path / rel, _sample_header_for_spec(spec))

    noise_files = (
        "node_modules/react/index.js",
        "apps/web/.next/server/app.js",
        "apps/admin/.angular/cache/data.js",
        ".venv/lib/site-packages/mod.py",
        "rust_svc/target/debug/main.rs",
        "ios/Pods/AFNetworking/core.m",
        ".gradle/caches/build.kt",
        ".terraform/providers/main.tf",
        "package-lock.json",
        "apps/web/dist/app.min.js",
        ".env",
        "certs/tls.key",
    )
    for rel in noise_files:
        _write(tmp_path / rel, "noise\n")
    _write(tmp_path / "rust_svc/Cargo.toml", "[package]\nname='svc'\n")

    result = SafeWorkspaceScanner(tmp_path).scan()
    kept_langs = {candidate.language for candidate in result.candidates}
    kept_paths = {candidate.relative_path for candidate in result.candidates}

    assert len(kept_langs) == len(ALL_LANGUAGE_SPECS)
    assert all(rel not in kept_paths for rel in noise_files)
