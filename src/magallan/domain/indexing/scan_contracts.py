"""Immutable workspace scan candidate, stats, and result contracts."""

from pydantic import Field

from magallan.domain.contracts import MagallanContract


class ScannedFileCandidate(MagallanContract):
    """Validated source or config file discovered by the workspace scanner."""

    relative_path: str
    language: str
    size_bytes: int = Field(strict=True, ge=0)
    mtime_ns: int = Field(strict=True, ge=0)


class WorkspaceScanStats(MagallanContract):
    """Exact diagnostic counters explaining every folder and file decision."""

    scanned_dirs: int = Field(default=0, strict=True, ge=0)
    pruned_dirs: int = Field(default=0, strict=True, ge=0)
    kept_files: int = Field(default=0, strict=True, ge=0)
    skipped_ignored: int = Field(default=0, strict=True, ge=0)
    skipped_secret: int = Field(default=0, strict=True, ge=0)
    skipped_unsupported: int = Field(default=0, strict=True, ge=0)
    skipped_binary: int = Field(default=0, strict=True, ge=0)
    skipped_too_large: int = Field(default=0, strict=True, ge=0)
    skipped_symlink: int = Field(default=0, strict=True, ge=0)
    skipped_unreadable: int = Field(default=0, strict=True, ge=0)


class WorkspaceScanResult(MagallanContract):
    """Deterministic output of scanning a repository root for indexable files."""

    candidates: tuple[ScannedFileCandidate, ...] = ()
    stats: WorkspaceScanStats = Field(default_factory=WorkspaceScanStats)
