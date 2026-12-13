"""Compiled 118-language lockfile, secret, and compiled/minified artifact catalogs."""

from magallan.domain.indexing.ignore_catalog import ECOSYSTEM_IGNORE_PROFILES

SECRET_FILE_SUFFIXES: tuple[str, ...] = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")
SECRET_SUBSTRINGS: tuple[str, ...] = ("credentials", "secrets")

UNIVERSAL_LOCK_AND_OS_NAMES: frozenset[str] = frozenset({".ds_store", "thumbs.db", "desktop.ini"})

LOCKFILE_NAMES: frozenset[str] = UNIVERSAL_LOCK_AND_OS_NAMES.union(
    *(profile.lockfiles for profile in ECOSYSTEM_IGNORE_PROFILES)
)

UNIVERSAL_ARTIFACT_SUFFIXES: tuple[str, ...] = (
    ".onnx",
    ".onnx.data",
    ".db",
    ".db-wal",
    ".db-shm",
    ".sqlite",
    ".sqlite3",
    ".sqlite-wal",
    ".sqlite-shm",
    ".log",
    ".tmp",
    ".bak",
    ".swp",
)

REDUNDANT_FILE_SUFFIXES: tuple[str, ...] = UNIVERSAL_ARTIFACT_SUFFIXES + tuple(
    suffix for profile in ECOSYSTEM_IGNORE_PROFILES for suffix in profile.artifact_suffixes
)


def is_secret_filename(file_name: str) -> bool:
    """Return True when file_name matches .env*, keystores, or credential files."""
    lowered = file_name.lower()
    if lowered == ".env" or lowered.startswith(".env."):
        return True
    if lowered.endswith(SECRET_FILE_SUFFIXES):
        return True
    return lowered.endswith(".json") and any(token in lowered for token in SECRET_SUBSTRINGS)


def is_redundant_artifact_name(file_name: str) -> bool:
    """Return True for lockfiles, minified bundles, source maps, and compiled artifacts."""
    lowered = file_name.lower()
    if lowered in LOCKFILE_NAMES:
        return True
    if ".hot-update." in lowered or ".tfstate." in lowered or ".so." in lowered:
        return True
    if lowered.startswith(".coverage"):
        return True
    return lowered.endswith(REDUNDANT_FILE_SUFFIXES)
