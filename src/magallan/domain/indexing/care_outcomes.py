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


class StatusCliState(StrEnum):
    """Structured health and progress state returned by magallan status."""

    HEALTHY = "healthy"
    RUNNING = "running"
    PAUSED = "paused"
    INTERRUPTED = "interrupted"
    FAILED = "failed"
    CORRUPT_DB = "corrupt-db"
    NOT_INDEXED = "not-indexed"


class StatusCommandOutcome(MagallanContract):
    """Read-only workspace index health and live progress returned by magallan status."""

    state: StatusCliState
    workspace_root: str
    storage_mode: str
    db_path: str
    mode: str = "none"
    indexed_files: int = Field(default=0, strict=True, ge=0)
    total_files: int = Field(default=0, strict=True, ge=0)
    progress_pct: float = Field(default=0.0, strict=True, ge=0.0)
    ai_ready_pct: float = Field(default=0.0, strict=True, ge=0.0)
    db_size_bytes: int = Field(default=0, strict=True, ge=0)
    has_backup: bool = False
    backup_valid: bool = False
    active_pid: int | None = None
    last_synced_at: str = ""
    stopped_at: str = ""
    stop_reason: str = ""
    message: str = ""


class DoctorCheckStatus(StrEnum):
    """Severity level of an individual magallan doctor diagnostic check."""

    OK = "ok"
    WARN = "warn"
    FAIL = "fail"


class DoctorCheckItem(MagallanContract):
    """Single diagnostic check result reported by magallan doctor."""

    key: str
    label: str
    status: DoctorCheckStatus
    summary: str
    advice: str = ""


class DoctorCommandOutcome(MagallanContract):
    """Full system and workspace diagnostic report returned by magallan doctor."""

    status: DoctorCheckStatus
    workspace_root: str
    storage_mode: str
    db_path: str
    checks: tuple[DoctorCheckItem, ...]
    passed_count: int = Field(default=0, strict=True, ge=0)
    warn_count: int = Field(default=0, strict=True, ge=0)
    fail_count: int = Field(default=0, strict=True, ge=0)
    message: str = ""


__all__ = [
    "BackupCliStatus",
    "BackupCommandOutcome",
    "CompactCliStatus",
    "CompactCommandOutcome",
    "DoctorCheckItem",
    "DoctorCheckStatus",
    "DoctorCommandOutcome",
    "RemoveCliStatus",
    "RemoveCommandOutcome",
    "RestoreCliStatus",
    "RestoreCommandOutcome",
    "StatusCliState",
    "StatusCommandOutcome",
]
