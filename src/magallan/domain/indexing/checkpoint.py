"""Pure pause/resume checkpoint contracts, progress math, and state transitions."""

from datetime import datetime
from enum import StrEnum

from pydantic import Field, field_validator

from magallan.domain.contracts import MagallanContract
from magallan.domain.indexing.indexing_plan import IndexingMode

MIN_INDEXING_PHASE = 1
MAX_INDEXING_PHASE = 2


class CheckpointStatus(StrEnum):
    """Lifecycle status of a resumable indexing checkpoint."""

    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


class IndexingCheckpoint(MagallanContract):
    """Immutable save-game bookmark tracking Phase 1 and Phase 2 progress."""

    mode: IndexingMode = IndexingMode.INSTANT
    status: CheckpointStatus = CheckpointStatus.IDLE
    phase: int = Field(default=MIN_INDEXING_PHASE, strict=True, ge=1, le=MAX_INDEXING_PHASE)
    last_file_path: str = ""
    last_symbol_id: str = ""
    processed_files: int = Field(default=0, strict=True, ge=0)
    total_files: int = Field(default=0, strict=True, ge=0)
    embedded_symbols: int = Field(default=0, strict=True, ge=0)
    total_symbols: int = Field(default=0, strict=True, ge=0)
    updated_at: datetime
    note: str = ""

    @field_validator("updated_at")
    @classmethod
    def _require_timezone_aware(cls, candidate_at: datetime) -> datetime:
        if candidate_at.tzinfo is None or candidate_at.utcoffset() is None:
            raise ValueError("updated_at must be timezone-aware UTC.")
        return candidate_at

    def progress_pct(self) -> float:
        """Compute bounded 0.0-100.0 completion percent without divide-by-zero."""
        if self.status == CheckpointStatus.COMPLETED:
            return 100.0
        if self.phase == MIN_INDEXING_PHASE:
            if self.total_files <= 0:
                return 0.0
            return min(100.0, round((self.processed_files / self.total_files) * 100.0, 2))
        if self.total_symbols <= 0:
            return 0.0
        return min(100.0, round((self.embedded_symbols / self.total_symbols) * 100.0, 2))

    def can_resume(self, target_mode: IndexingMode | None = None) -> bool:
        """Return True when interrupted/paused or upgrading Instant -> Short-Card AI."""
        if self.status in {
            CheckpointStatus.RUNNING,
            CheckpointStatus.PAUSED,
            CheckpointStatus.FAILED,
        }:
            return True
        return bool(
            self.status == CheckpointStatus.COMPLETED
            and target_mode == IndexingMode.SHORT_CARD_AI
            and self.mode == IndexingMode.INSTANT
        )

    def resolve_resume_symbol_cursor(self, *, vectors_reset: bool = False) -> str:
        """Return safe resume symbol_id cursor, resetting to '' if vectors were wiped."""
        if vectors_reset or self.phase == MIN_INDEXING_PHASE:
            return ""
        return self.last_symbol_id


def start_checkpoint(
    mode: IndexingMode,
    *,
    total_files: int,
    updated_at: datetime,
    total_symbols: int = 0,
) -> IndexingCheckpoint:
    """Create a fresh running checkpoint at the start of Phase 1."""
    return IndexingCheckpoint(
        mode=mode,
        status=CheckpointStatus.RUNNING,
        phase=MIN_INDEXING_PHASE,
        total_files=total_files,
        total_symbols=total_symbols,
        updated_at=updated_at,
    )


def pause_checkpoint(
    checkpoint: IndexingCheckpoint,
    *,
    updated_at: datetime,
    note: str = "",
) -> IndexingCheckpoint:
    """Transition a running checkpoint to paused while preserving saved cursors."""
    if checkpoint.status in {CheckpointStatus.PAUSED, CheckpointStatus.COMPLETED}:
        return checkpoint
    return checkpoint.model_copy(
        update={
            "status": CheckpointStatus.PAUSED,
            "updated_at": updated_at,
            "note": note or checkpoint.note,
        }
    )


def complete_checkpoint(
    checkpoint: IndexingCheckpoint,
    *,
    updated_at: datetime,
) -> IndexingCheckpoint:
    """Mark checkpoint completed with counts clamped cleanly to totals."""
    return checkpoint.model_copy(
        update={
            "status": CheckpointStatus.COMPLETED,
            "processed_files": max(checkpoint.processed_files, checkpoint.total_files),
            "embedded_symbols": (
                max(checkpoint.embedded_symbols, checkpoint.total_symbols)
                if checkpoint.mode == IndexingMode.SHORT_CARD_AI
                else checkpoint.embedded_symbols
            ),
            "updated_at": updated_at,
            "note": "",
        }
    )


def fail_checkpoint(
    checkpoint: IndexingCheckpoint,
    *,
    updated_at: datetime,
    note: str,
) -> IndexingCheckpoint:
    """Record a typed failure reason while preserving cursors for later resume."""
    return checkpoint.model_copy(
        update={"status": CheckpointStatus.FAILED, "updated_at": updated_at, "note": note}
    )


def format_checkpoint_stop_alert(checkpoint: IndexingCheckpoint | None) -> str | None:
    """Format stop timestamp, reason, and recovery hint when indexing paused or failed."""
    if checkpoint is None or checkpoint.status not in {
        CheckpointStatus.FAILED,
        CheckpointStatus.PAUSED,
    }:
        return None
    stamp = checkpoint.updated_at.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    reason = checkpoint.note.strip() or (
        "Indexing paused"
        if checkpoint.status == CheckpointStatus.PAUSED
        else "Indexing stopped unexpectedly"
    )
    action = (
        "Free disk space or check 'magallan doctor', then run 'magallan resume' or 'magallan sync'."
        if "ssd" in reason.lower() or checkpoint.status == CheckpointStatus.FAILED
        else "Run 'magallan resume' to continue."
    )
    return f"Stopped on {stamp} — {reason}. {action}"


class PauseCliStatus(StrEnum):
    """Structured outcome state returned by magallan pause."""

    PAUSED = "paused"
    ALREADY_PAUSED = "already-paused"
    NOTHING_RUNNING = "nothing-running"
    ALREADY_STOPPED = "already-stopped"
    NOT_INDEXED = "not-indexed"
    CORRUPT_DB = "corrupt-db"


class PauseCommandOutcome(MagallanContract):
    """Summary returned by magallan pause across terminal and IDEs."""

    status: PauseCliStatus
    mode: str = "none"
    workspace_root: str
    storage_mode: str
    db_path: str
    phase: int = Field(default=0, strict=True, ge=0)
    progress_pct: float = Field(default=0.0, strict=True, ge=0.0, le=100.0)
    paused_at: datetime | None = None
    message: str = ""


class ResumeCliStatus(StrEnum):
    """Structured outcome state returned by magallan resume."""

    RESUMED = "resumed"
    ALREADY_COMPLETE = "already-complete"
    ALREADY_RUNNING = "already-running"
    NOT_INDEXED = "not-indexed"
    MODE_LOCKED = "mode-locked"
    PAUSED = "paused"
    CORRUPT_DB = "corrupt-db"
    FAILED = "failed"


class ResumeCommandOutcome(MagallanContract):
    """Summary returned by magallan resume across terminal and IDEs."""

    status: ResumeCliStatus
    mode: str = "none"
    workspace_root: str
    storage_mode: str
    db_path: str
    phase: int = Field(default=0, strict=True, ge=0)
    total_files: int = Field(default=0, strict=True, ge=0)
    parsed_files: int = Field(default=0, strict=True, ge=0)
    deleted_files: int = Field(default=0, strict=True, ge=0)
    skipped_unchanged_files: int = Field(default=0, strict=True, ge=0)
    embedded_symbols: int = Field(default=0, strict=True, ge=0)
    provider_used: str = ""
    elapsed_seconds: float = Field(default=0.0, strict=True, ge=0.0)
    db_size_bytes: int = Field(default=0, strict=True, ge=0)
    message: str = ""
    diagnostics: tuple[str, ...] = ()


class RebuildCliStatus(StrEnum):
    """Structured outcome state returned by magallan rebuild."""

    REBUILT = "rebuilt"
    EMPTY_REPO = "empty-repo"
    ALREADY_RUNNING = "already-running"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    FAILED = "failed"


class RebuildCommandOutcome(MagallanContract):
    """Summary returned by magallan rebuild across terminal and IDEs."""

    status: RebuildCliStatus
    mode: str = "none"
    workspace_root: str
    storage_mode: str
    db_path: str
    replaced_existing: bool = False
    total_files: int = Field(default=0, strict=True, ge=0)
    parsed_files: int = Field(default=0, strict=True, ge=0)
    embedded_symbols: int = Field(default=0, strict=True, ge=0)
    provider_used: str = ""
    elapsed_seconds: float = Field(default=0.0, strict=True, ge=0.0)
    db_size_bytes: int = Field(default=0, strict=True, ge=0)
    message: str = ""
    diagnostics: tuple[str, ...] = ()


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
