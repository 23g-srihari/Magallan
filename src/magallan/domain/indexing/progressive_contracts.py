"""Pure progressive indexing contracts, SSD free-space guards, and CPU thread tuning."""

from pydantic import Field

from magallan.domain.contracts import MagallanContract, require_strict_int
from magallan.domain.indexing.checkpoint import IndexingCheckpoint
from magallan.domain.indexing.indexing_plan import IndexingMode
from magallan.domain.indexing.scan_contracts import WorkspaceScanStats

PHASE1_SSD_BUFFER_BYTES = 100_000_000
PHASE2_SSD_BUFFER_BYTES = 500_000_000
SSD_GROWTH_MULTIPLIER = 1.5
MIN_CPU_ONNX_THREADS = 2
MAX_CPU_ONNX_THREADS = 4


class IndexingProgress(MagallanContract):
    """Live telemetry event emitted during Phase 1 parsing and Phase 2 embedding."""

    phase: int = Field(strict=True, ge=1, le=2)
    mode: IndexingMode
    processed: int = Field(strict=True, ge=0)
    total: int = Field(strict=True, ge=0)
    current_item: str = ""
    items_per_second: float = Field(default=0.0, strict=True, ge=0.0)
    eta_seconds: float = Field(default=0.0, strict=True, ge=0.0)
    provider: str = "CPUExecutionProvider"
    percent: float = Field(default=0.0, strict=True, ge=0.0, le=100.0)


class SsdGuardResult(MagallanContract):
    """Result of checking available disk bytes against projected index growth."""

    allowed: bool
    free_bytes: int = Field(strict=True, ge=0)
    required_bytes: int = Field(strict=True, ge=0)
    reason: str = ""


class IndexingRunResult(MagallanContract):
    """Complete summary returned after an index() or resume() run finishes or pauses."""

    mode: IndexingMode
    checkpoint: IndexingCheckpoint
    scan_stats: WorkspaceScanStats = Field(default_factory=WorkspaceScanStats)
    parsed_files: int = Field(default=0, strict=True, ge=0)
    skipped_unchanged_files: int = Field(default=0, strict=True, ge=0)
    deleted_files: int = Field(default=0, strict=True, ge=0)
    failed_files: int = Field(default=0, strict=True, ge=0)
    embedded_symbols: int = Field(default=0, strict=True, ge=0)
    provider_used: str = "CPUExecutionProvider"
    paused: bool = False
    diagnostics: tuple[str, ...] = ()


def check_ssd_free_space(
    free_bytes: int,
    estimated_db_bytes: int,
    *,
    buffer_bytes: int = PHASE2_SSD_BUFFER_BYTES,
) -> SsdGuardResult:
    """Verify free disk bytes cover 1.5x estimated index size plus safety buffer."""
    checked_free = require_strict_int(free_bytes, "free_bytes", minimum=0)
    checked_est = require_strict_int(estimated_db_bytes, "estimated_db_bytes", minimum=0)
    checked_buf = require_strict_int(buffer_bytes, "buffer_bytes", minimum=0)
    required = int(checked_est * SSD_GROWTH_MULTIPLIER) + checked_buf
    if checked_free >= required:
        return SsdGuardResult(allowed=True, free_bytes=checked_free, required_bytes=required)
    free_mb = checked_free / (1024 * 1024)
    req_mb = required / (1024 * 1024)
    return SsdGuardResult(
        allowed=False,
        free_bytes=checked_free,
        required_bytes=required,
        reason=(
            f"Insufficient free SSD space ({free_mb:.1f} MB free, "
            f"requires >= {req_mb:.1f} MB including safety buffer)."
        ),
    )


def compute_cpu_onnx_threads(logical_cores: int | None) -> int:
    """Compute safe CPU intra-op thread count bounded to min(4, max(2, cores // 2))."""
    if logical_cores is None or logical_cores <= 0:
        return MIN_CPU_ONNX_THREADS
    return min(MAX_CPU_ONNX_THREADS, max(MIN_CPU_ONNX_THREADS, logical_cores // 2))
