"""Pure indexing mode selection, hardware-aware estimates, and user choice prompt."""

from enum import StrEnum

from pydantic import Field

from magallan.domain.contracts import MagallanContract, require_strict_int

AVG_SYMBOLS_PER_FILE = 10
BASE_CORES_BASELINE = 2
MAX_CORE_SCALE_FACTOR = 4.0
INSTANT_FILES_PER_SECOND = 28.0
SHORT_CARD_CPU_SYMBOLS_PER_SECOND = 6.0
SHORT_CARD_GPU_SYMBOLS_PER_SECOND = 200.0
EST_BASE_BYTES_PER_FILE = 4096
EST_VECTOR_BYTES_PER_SYMBOL = 640
SECONDS_PER_MINUTE = 60


class IndexingMode(StrEnum):
    """Explicit user-selected indexing mode preventing silent background AI work."""

    INSTANT = "instant"
    SHORT_CARD_AI = "short_card_ai"
    CLOUD = "cloud"


class IndexingEstimate(MagallanContract):
    """Transparent pre-run time, hardware, and storage estimate across Phase 1 and Phase 2."""

    total_files: int = Field(strict=True, ge=0)
    estimated_symbols: int = Field(strict=True, ge=0)
    cpu_cores: int = Field(default=BASE_CORES_BASELINE, strict=True, ge=1)
    has_gpu: bool = False
    instant_est_seconds: float = Field(strict=True, ge=0.0)
    short_card_cpu_est_seconds: float = Field(strict=True, ge=0.0)
    short_card_gpu_est_seconds: float = Field(strict=True, ge=0.0)
    estimated_phase1_bytes: int = Field(default=0, strict=True, ge=0)
    estimated_db_bytes: int = Field(strict=True, ge=0)


def estimate_indexing_plan(
    total_files: int,
    *,
    estimated_symbols: int | None = None,
    cpu_cores: int | None = None,
    has_gpu: bool = False,
) -> IndexingEstimate:
    """Compute hardware-aware time and DB size estimates from file and symbol counts."""
    checked_files = require_strict_int(total_files, "total_files", minimum=0)
    cores = (
        BASE_CORES_BASELINE
        if cpu_cores is None
        else require_strict_int(cpu_cores, "cpu_cores", minimum=1)
    )
    symbol_total = (
        checked_files * AVG_SYMBOLS_PER_FILE
        if estimated_symbols is None
        else require_strict_int(estimated_symbols, "estimated_symbols", minimum=0)
    )
    if checked_files == 0 and symbol_total == 0:
        return IndexingEstimate(
            total_files=0,
            estimated_symbols=0,
            cpu_cores=cores,
            has_gpu=has_gpu,
            instant_est_seconds=0.0,
            short_card_cpu_est_seconds=0.0,
            short_card_gpu_est_seconds=0.0,
            estimated_phase1_bytes=0,
            estimated_db_bytes=0,
        )
    core_scale = min(MAX_CORE_SCALE_FACTOR, max(1.0, cores / BASE_CORES_BASELINE))
    instant_secs = round(checked_files / (INSTANT_FILES_PER_SECOND * core_scale), 2)
    cpu_secs = round(symbol_total / (SHORT_CARD_CPU_SYMBOLS_PER_SECOND * core_scale), 2)
    gpu_secs = round(symbol_total / SHORT_CARD_GPU_SYMBOLS_PER_SECOND, 2)
    phase1_bytes = checked_files * EST_BASE_BYTES_PER_FILE
    db_bytes = phase1_bytes + (symbol_total * EST_VECTOR_BYTES_PER_SYMBOL)
    return IndexingEstimate(
        total_files=checked_files,
        estimated_symbols=symbol_total,
        cpu_cores=cores,
        has_gpu=has_gpu,
        instant_est_seconds=instant_secs,
        short_card_cpu_est_seconds=cpu_secs,
        short_card_gpu_est_seconds=gpu_secs,
        estimated_phase1_bytes=phase1_bytes,
        estimated_db_bytes=db_bytes,
    )


def format_duration_label(seconds: float) -> str:
    """Format seconds into a compact human-readable duration string."""
    if seconds < 1.0:
        return "<1s"
    rounded = round(seconds)
    if rounded < SECONDS_PER_MINUTE:
        return f"~{rounded}s"
    minutes, rem_secs = divmod(rounded, SECONDS_PER_MINUTE)
    if minutes < SECONDS_PER_MINUTE:
        return f"~{minutes}m {rem_secs}s" if rem_secs else f"~{minutes}m"
    hours, rem_mins = divmod(minutes, SECONDS_PER_MINUTE)
    return f"~{hours}h {rem_mins}m" if rem_mins else f"~{hours}h"


def format_indexing_choice_prompt(estimate: IndexingEstimate) -> str:
    """Render an explicit mode menu showing hardware times, disk size, and accuracy."""
    est_mb = estimate.estimated_db_bytes / (1024 * 1024)
    hw_note = (
        f"{estimate.cpu_cores} cores, GPU detected"
        if estimate.has_gpu
        else f"{estimate.cpu_cores} cores, CPU"
    )
    ai_time = (
        f"{format_duration_label(estimate.short_card_gpu_est_seconds)} GPU"
        if estimate.has_gpu
        else f"{format_duration_label(estimate.short_card_cpu_est_seconds)} CPU / "
        f"{format_duration_label(estimate.short_card_gpu_est_seconds)} GPU"
    )
    return "\n".join(
        (
            f"Found {estimate.total_files} files (~{estimate.estimated_symbols} symbols, "
            f"~{est_mb:.1f} MB index | {hw_note}):",
            f"  [1] Instant Mode (default): "
            f"{format_duration_label(estimate.instant_est_seconds)} "
            "— all 8 zoom levels + exact/FTS5 (~75-85% Recall@5), 0 AI wait.",
            f"  [2] Short-Card AI Mode: Instant + semantic vectors ({ai_time}) "
            "— full conceptual + keyword hybrid (~90%+ Recall@5).",
        )
    )
