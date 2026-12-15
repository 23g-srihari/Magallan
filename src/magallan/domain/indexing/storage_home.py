"""Pure cross-OS global AppData path resolution and repo-slug contracts."""

import re
import sys
import unicodedata
from collections.abc import Mapping
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from magallan.domain.contracts import MagallanContract
from magallan.domain.contracts.base import require_non_blank, require_utc_datetime

WORKSPACE_META_FILENAME = "workspace.json"
INDEX_DB_FILENAME = "index.db"
MAX_SLUG_CHARS = 40
HASH_SUFFIX_CHARS = 12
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
