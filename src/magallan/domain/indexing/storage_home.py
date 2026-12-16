"""Pure cross-OS global AppData path resolution and repo-slug contracts."""

import re
import sys
import unicodedata
from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from hashlib import sha256
from pathlib import Path

from pydantic import Field

from magallan.domain.contracts import MagallanContract
from magallan.domain.contracts.base import require_non_blank, require_utc_datetime

WORKSPACE_META_FILENAME = "workspace.json"
INDEX_DB_FILENAME = "index.db"
MAX_SLUG_CHARS = 40
HASH_SUFFIX_CHARS = 12
BYTES_PER_KIB = 1024
NON_SLUG_PATTERN = re.compile(r"[^a-z0-9]+")


class WorkspaceIndexRecord(MagallanContract):
    """Sidecar metadata stored beside an AppData index binding it to its repository."""

    workspace_root: str
    folder_key: str
    storage_mode: str
    created_at: datetime

    @property
    def is_local(self) -> bool:
        """Return True when the index lives inside the repository's local folder."""
        return self.storage_mode == "local"


def canonical_workspace_key(
    workspace_root: Path,
    *,
    platform_name: str = sys.platform,
) -> str:
    """Return canonical string key respecting Windows case-insensitivity."""
    resolved = workspace_root.expanduser().resolve(strict=False)
    posix_path = resolved.as_posix().rstrip("/") or "/"
    if platform_name.startswith("win"):
        return posix_path.lower()
    return posix_path


def sanitize_repo_slug(raw_name: str) -> str:
    """Turn arbitrary folder names into clean lowercase ASCII kebab slugs."""
    ascii_text = (
        unicodedata.normalize("NFKD", raw_name).encode("ascii", "ignore").decode("ascii").lower()
    )
    slug = NON_SLUG_PATTERN.sub("-", ascii_text).strip("-")
    trimmed = slug[:MAX_SLUG_CHARS].strip("-")
    return trimmed or "repo"


def compute_workspace_hash(
    workspace_root: Path,
    *,
    platform_name: str = sys.platform,
) -> str:
    """Compute a deterministic 12-hex digest preventing same-name repo collisions."""
    canon_key = canonical_workspace_key(workspace_root, platform_name=platform_name)
    return sha256(canon_key.encode("utf-8")).hexdigest()[:HASH_SUFFIX_CHARS]


def build_workspace_folder_name(
    workspace_root: Path,
    *,
    platform_name: str = sys.platform,
) -> str:
    """Build AppData folder key '<slug>-<hash>' uniquely identifying a codebase."""
    resolved = workspace_root.expanduser().resolve(strict=False)
    slug = sanitize_repo_slug(resolved.name)
    digest = compute_workspace_hash(resolved, platform_name=platform_name)
    return f"{slug}-{digest}"


def resolve_os_indexes_root(
    *,
    platform_name: str = sys.platform,
    env: Mapping[str, str] | None = None,
    home_dir: Path | None = None,
) -> Path:
    """Resolve the cross-OS base directory holding isolated per-repository indexes."""
    env_map = env if env is not None else {}
    custom_dir = env_map.get("MAGALLAN_DATA_DIR", "").strip()
    if custom_dir:
        return Path(custom_dir).expanduser().resolve(strict=False) / "indexes"
    home = (home_dir or Path.home()).expanduser().resolve(strict=False)
    if platform_name.startswith("win"):
        local_app_data = env_map.get("LOCALAPPDATA", "").strip()
        base = Path(local_app_data).expanduser() if local_app_data else (home / "AppData" / "Local")
        return base.resolve(strict=False) / "Magallan" / "indexes"
    if platform_name == "darwin":
        return home / "Library" / "Application Support" / "Magallan" / "indexes"
    xdg_data = env_map.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg_data).expanduser() if xdg_data else (home / ".local" / "share")
    return base.resolve(strict=False) / "magallan" / "indexes"


class WorkspaceEntryStatus(StrEnum):
    """Health and existence status for one stored workspace index directory."""

    OK = "ok"
    EMPTY = "empty"
    MISSING_REPO = "missing-repo"
    CORRUPT_DB = "corrupt-db"
    ORPHAN = "orphan"


class WorkspaceIndexEntry(MagallanContract):
    """Summary of one indexed repository discovered in global storage."""

    folder_key: str
    workspace_root: str
    status: WorkspaceEntryStatus
    total_files: int = Field(default=0, strict=True, ge=0)
    total_symbols: int = Field(default=0, strict=True, ge=0)
    embedded_symbols: int = Field(default=0, strict=True, ge=0)
    size_bytes: int = Field(default=0, strict=True, ge=0)
    db_path: str

    @property
    def mode_label(self) -> str:
        """Return human label showing whether Smart AI vectors, Fast AST, or Empty."""
        if self.embedded_symbols > 0:
            return "Smart AI"
        if self.total_files > 0:
            return "Fast"
        return "Empty"


class WorkspaceConfigSnapshot(MagallanContract):
    """Read-only snapshot of resolved workspace storage and auto CPU thread limits."""

    workspace_root: str
    folder_key: str
    storage_mode: str
    indexes_root: str
    db_path: str
    db_exists: bool
    has_magallanignore: bool
    data_dir_overridden: bool = False
    detected_cpu_cores: int | None = Field(default=None, strict=True, ge=1)
    fast_workers: int = Field(strict=True, ge=1)
    smart_cpu_threads: int = Field(strict=True, ge=1)
    smart_burst_threads: int = Field(strict=True, ge=1)
    gpu_providers: tuple[str, ...] = ()


class PruneWorkspacesResult(MagallanContract):
    """Outcome summary from previewing or deleting stale global workspace indexes."""

    candidates: tuple[WorkspaceIndexEntry, ...] = ()
    removed: tuple[WorkspaceIndexEntry, ...] = ()
    failed: tuple[tuple[str, str], ...] = ()
    freed_bytes: int = Field(default=0, strict=True, ge=0)
    dry_run: bool = False


def is_prunable_workspace_entry(
    entry: WorkspaceIndexEntry,
    *,
    repo_dir_exists: bool,
) -> bool:
    """Return True when a stored index belongs to a missing or orphan repository."""
    if entry.status in {WorkspaceEntryStatus.MISSING_REPO, WorkspaceEntryStatus.ORPHAN}:
        return True
    if entry.status == WorkspaceEntryStatus.CORRUPT_DB:
        return entry.workspace_root == "<unknown>" or not repo_dir_exists
    return False


def format_bytes_human(size_bytes: int) -> str:
    """Format byte counts cleanly as B, KB, MB, or GB."""
    if size_bytes < BYTES_PER_KIB:
        return f"{size_bytes} B"
    kb_val = size_bytes / float(BYTES_PER_KIB)
    if kb_val < BYTES_PER_KIB:
        return f"{kb_val:.1f} KB"
    mb_val = kb_val / float(BYTES_PER_KIB)
    if mb_val < BYTES_PER_KIB:
        return f"{mb_val:.1f} MB"
    return f"{mb_val / float(BYTES_PER_KIB):.2f} GB"


def build_workspace_record(
    workspace_root: Path,
    folder_key: str,
    *,
    is_local: bool,
    created_at: datetime,
) -> WorkspaceIndexRecord:
    """Construct a validated workspace sidecar record."""
    return WorkspaceIndexRecord(
        workspace_root=require_non_blank(
            workspace_root.resolve(strict=False).as_posix(), "workspace_root"
        ),
        folder_key=require_non_blank(folder_key, "folder_key"),
        storage_mode="local" if is_local else "global",
        created_at=require_utc_datetime(created_at),
    )
