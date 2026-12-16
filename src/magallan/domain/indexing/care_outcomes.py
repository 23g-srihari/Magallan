"""Outcome contracts for compact, backup, restore, and remove CLI commands."""

from enum import StrEnum

from pydantic import Field

from magallan.domain.contracts.base import MagallanContract


class CompactCliStatus(StrEnum):
    """Structured outcome state returned by magallan compact."""

    COMPACTED = "compacted"
    ALREADY_COMPACT = "already-compact"
    NOT_INDEXED = "not-indexed"
    ALREADY_RUNNING = "already-running"
    CORRUPT_DB = "corrupt-db"
    FAILED = "failed"


class CompactCommandOutcome(MagallanContract):
    """Before/after disk compaction summary returned by magallan compact."""

    status: CompactCliStatus
    workspace_root: str
    storage_mode: str
    db_path: str
    before_bytes: int = Field(default=0, strict=True, ge=0)
    after_bytes: int = Field(default=0, strict=True, ge=0)
    reclaimed_bytes: int = Field(default=0, strict=True, ge=0)
    elapsed_seconds: float = Field(default=0.0, strict=True, ge=0.0)
    message: str = ""


class BackupCliStatus(StrEnum):
    """Structured outcome state returned by magallan backup."""

    BACKED_UP = "backed-up"
    DELETED = "deleted"
    NO_BACKUP = "no-backup"
    NOT_INDEXED = "not-indexed"
    ALREADY_RUNNING = "already-running"
    CORRUPT_DB = "corrupt-db"
    FAILED = "failed"


class BackupCommandOutcome(MagallanContract):
    """Verified snapshot summary returned by magallan backup."""

    status: BackupCliStatus
    workspace_root: str
    storage_mode: str
    db_path: str
    backup_path: str = ""
    backup_bytes: int = Field(default=0, strict=True, ge=0)
    replaced_existing: bool = False
    elapsed_seconds: float = Field(default=0.0, strict=True, ge=0.0)
    message: str = ""


class RestoreCliStatus(StrEnum):
    """Structured outcome state returned by magallan restore."""

    HEALTHY = "healthy"
    REPAIRED_IN_PLACE = "repaired-in-place"
    RESTORED_BACKUP = "restored-backup"
    NOT_INDEXED = "not-indexed"
    ALREADY_RUNNING = "already-running"
    NEEDS_REBUILD = "needs-rebuild"
    CANCELLED = "cancelled"
    FAILED = "failed"


class RestoreCommandOutcome(MagallanContract):
    """Non-destructive repair or .bak restore summary returned by magallan restore."""

    status: RestoreCliStatus
    workspace_root: str
    storage_mode: str
    db_path: str
    backup_path: str = ""
    preserved_vectors: bool = True
    db_size_bytes: int = Field(default=0, strict=True, ge=0)
    elapsed_seconds: float = Field(default=0.0, strict=True, ge=0.0)
    message: str = ""


class RemoveCliStatus(StrEnum):
    """Structured outcome state returned by magallan remove."""

    REMOVED = "removed"
    NOT_INDEXED = "not-indexed"
    ALREADY_RUNNING = "already-running"
    CANCELLED = "cancelled"
    FAILED = "failed"


class RemoveCommandOutcome(MagallanContract):
    """Workspace index deletion summary returned by magallan remove."""

    status: RemoveCliStatus
    scope: str = "repo"
    workspace_root: str = ""
    storage_mode: str = ""
    removed_count: int = Field(default=0, strict=True, ge=0)
    freed_bytes: int = Field(default=0, strict=True, ge=0)
    kept_backup: bool = False
    elapsed_seconds: float = Field(default=0.0, strict=True, ge=0.0)
    message: str = ""


__all__ = [
    "BackupCliStatus",
    "BackupCommandOutcome",
    "CompactCliStatus",
    "CompactCommandOutcome",
    "RemoveCliStatus",
    "RemoveCommandOutcome",
    "RestoreCliStatus",
    "RestoreCommandOutcome",
]
