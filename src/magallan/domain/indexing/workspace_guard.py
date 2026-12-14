"""Pure workspace root guards, codebase markers, and MCP input boundary helpers."""

from pathlib import Path, PurePosixPath

from magallan.config import DEFAULT_MAX_TOKENS, MAX_PACK_TOKENS, MIN_PACK_TOKENS

AUTO_INDEX_MAX_FILES = 2500
BLOCKED_PERSONAL_DIR_NAMES = frozenset(
    {
        "desktop",
        "downloads",
        "documents",
        "pictures",
        "music",
        "videos",
        "appdata",
        "application support",
        "onedrive",
    }
)
BLOCKED_SYSTEM_ROOTS = frozenset(
    {
        "/bin",
        "/boot",
        "/dev",
        "/etc",
        "/lib",
        "/proc",
        "/sbin",
        "/sys",
        "/usr",
        "/var",
        "/tmp",
        "/system",
        "/library",
        "/applications",
        "c:/windows",
        "c:/program files",
        "c:/program files (x86)",
        "c:/programdata",
    }
)
CODEBASE_MANIFEST_MARKERS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "package.json",
        "tsconfig.json",
        "cargo.toml",
        "go.mod",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "gemfile",
        "composer.json",
        "cmakelists.txt",
        "makefile",
        "mix.exs",
        "pubspec.yaml",
        "magallan.toml",
    }
)


def is_dangerous_broad_root(
    candidate_path: Path,
    *,
    home_dir: Path | None = None,
) -> tuple[bool, str]:
    """Reject drive/filesystem roots, home dirs, Desktop, Downloads, and system dirs."""
    resolved = candidate_path.expanduser().resolve(strict=False)
    posix_lower = resolved.as_posix().rstrip("/").lower()
    if not posix_lower or len(resolved.parts) <= 1:
        return True, f"Refusing filesystem root directory: {resolved}"
    if posix_lower in BLOCKED_SYSTEM_ROOTS or resolved.parent == resolved:
        return True, f"Refusing system root directory: {resolved}"
    effective_home = (home_dir or Path.home()).expanduser().resolve(strict=False)
    if resolved == effective_home:
        return True, f"Refusing user home directory as a single codebase: {resolved}"
    name_lower = resolved.name.lower()
    if resolved.parent == effective_home and name_lower in BLOCKED_PERSONAL_DIR_NAMES:
        return True, f"Refusing personal directory '{resolved.name}': {resolved}"
    onedrive_home = effective_home / "OneDrive"
    if resolved.parent == onedrive_home and name_lower in BLOCKED_PERSONAL_DIR_NAMES:
        return True, f"Refusing OneDrive personal directory '{resolved.name}': {resolved}"
    return False, ""


def has_codebase_manifest_entry(entry_name: str) -> bool:
    """Return True when a filename matches a known VCS or language project marker."""
    return entry_name.strip().lower() in CODEBASE_MANIFEST_MARKERS


def clamp_mcp_max_tokens(
    raw_tokens: int | None,
    *,
    default_tokens: int = DEFAULT_MAX_TOKENS,
) -> int:
    """Clamp requested MCP token budgets inside safe pack boundaries."""
    if raw_tokens is None or isinstance(raw_tokens, bool):
        return default_tokens
    return max(MIN_PACK_TOKENS, min(MAX_PACK_TOKENS, int(raw_tokens)))


def validate_mcp_relative_path(raw_path: str) -> str:
    """Normalize and guard a relative file or folder path against traversal and NULs."""
    if "\x00" in raw_path:
        raise ValueError("Path must not contain NUL bytes.")
    normalized = raw_path.replace("\\", "/").strip()
    if not normalized:
        raise ValueError("Path must not be blank.")
    pure = PurePosixPath(normalized.lstrip("/"))
    if ".." in pure.parts:
        raise ValueError(f"Path must stay inside workspace without '..': {raw_path!r}")
    cleaned = pure.as_posix()
    if not cleaned or cleaned == ".":
        raise ValueError("Path must identify a file or folder inside the workspace.")
    return cleaned
