"""Compiled 118-language noise directory and monorepo build-output catalogs."""

from pathlib import PurePosixPath

from magallan.domain.indexing.ecosystem_profiles import CORE_ECOSYSTEM_IGNORE_PROFILES
from magallan.domain.indexing.ecosystem_profiles_extended import EXTENDED_ECOSYSTEM_IGNORE_PROFILES

ECOSYSTEM_IGNORE_PROFILES = (
    *CORE_ECOSYSTEM_IGNORE_PROFILES,
    *EXTENDED_ECOSYSTEM_IGNORE_PROFILES,
)

UNIVERSAL_PRUNED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".bzr",
        ".magallan",
        ".idea",
        ".vscode",
        ".vs",
        ".fleet",
        ".zed",
        ".cache",
        ".fastembed_cache",
        ".flashrank_cache",
        "tmp",
        ".tmp",
    }
)

ALWAYS_PRUNED_DIR_NAMES: frozenset[str] = UNIVERSAL_PRUNED_DIRS.union(
    *(profile.pruned_dirs for profile in ECOSYSTEM_IGNORE_PROFILES)
)

ALWAYS_PRUNED_DIR_PREFIXES: tuple[str, ...] = ("cmake-build-", "_minted-", "bazel-")
ALWAYS_PRUNED_DIR_SUFFIXES: tuple[str, ...] = (".egg-info", ".dsym", ".xcframework")

CONTEXT_OUTPUT_DIR_NAMES: frozenset[str] = frozenset(
    {"build", "dist", "out", "target", "bin", "obj", "vendor", "output", "coverage", "_site"}
)

SOURCE_TREE_ANCESTORS: frozenset[str] = frozenset(
    {"src", "app", "domain", "pkg", "cmd", "internal", "lib", "core", "modules"}
)

PROJECT_MANIFEST_MARKERS: frozenset[str] = frozenset(
    {
        "package.json",
        "tsconfig.json",
        "angular.json",
        "cargo.toml",
        "go.mod",
        "go.work",
        "pyproject.toml",
        "setup.py",
        "composer.json",
        "gemfile",
        "pubspec.yaml",
        "package.swift",
        "mix.exs",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "cmakelists.txt",
        "makefile",
        "stack.yaml",
        "cabal.project",
    }
)


def is_always_pruned_dir(dir_name: str) -> bool:
    """Return True when dir_name is an unambiguous dependency, VCS, or cache folder."""
    lowered = dir_name.lower()
    if lowered in ALWAYS_PRUNED_DIR_NAMES:
        return True
    if lowered.startswith(ALWAYS_PRUNED_DIR_PREFIXES):
        return True
    return lowered.endswith(ALWAYS_PRUNED_DIR_SUFFIXES)


def is_context_output_dir(
    dir_name: str,
    ancestor_parts: tuple[str, ...],
    *,
    has_adjacent_manifest: bool,
) -> bool:
    """Return True when an output dir (dist/build/target/vendor) is a safe build prune."""
    lowered = dir_name.lower()
    if lowered not in CONTEXT_OUTPUT_DIR_NAMES:
        return False
    if has_adjacent_manifest or not ancestor_parts:
        return True
    return not any(part.lower() in SOURCE_TREE_ANCESTORS for part in ancestor_parts)


def has_project_manifest_name(entry_names: frozenset[str]) -> bool:
    """Return True when any lowercase entry name in a folder is a known build manifest."""
    return any(name in PROJECT_MANIFEST_MARKERS or name.endswith(".csproj") for name in entry_names)


def strip_path_parts(rel_posix_path: str) -> tuple[str, ...]:
    """Split a forward-slash relative path into non-empty segments."""
    return tuple(PurePosixPath(rel_posix_path.replace("\\", "/")).parts)
