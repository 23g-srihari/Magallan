"""Pure indexing mode selection, transparent time/disk estimates, and prompt formatting."""

from enum import StrEnum

from pydantic import Field

from magallan.domain.contracts import MagallanContract, require_strict_int

AVG_SYMBOLS_PER_FILE = 10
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
    """Transparent pre-run time and storage estimate across Phase 1 and Phase 2."""

    total_files: int = Field(strict=True, ge=0)
    estimated_symbols: int = Field(strict=True, ge=0)
    instant_est_seconds: float = Field(strict=True, ge=0.0)
    short_card_cpu_est_seconds: float = Field(strict=True, ge=0.0)
    short_card_gpu_est_seconds: float = Field(strict=True, ge=0.0)
    estimated_db_bytes: int = Field(strict=True, ge=0)


def estimate_indexing_plan(
    total_files: int,
    *,
    estimated_symbols: int | None = None,
) -> IndexingEstimate:
    """Compute transparent time and DB size estimates from file and symbol counts."""
    checked_files = require_strict_int(total_files, "total_files", minimum=0)
    if estimated_symbols is None:
        symbol_total = checked_files * AVG_SYMBOLS_PER_FILE
    else:
        symbol_total = require_strict_int(estimated_symbols, "estimated_symbols", minimum=0)
    if checked_files == 0 and symbol_total == 0:
        return IndexingEstimate(
            total_files=0,
            estimated_symbols=0,
            instant_est_seconds=0.0,
            short_card_cpu_est_seconds=0.0,
            short_card_gpu_est_seconds=0.0,
            estimated_db_bytes=0,
        )
    instant_secs = round(checked_files / INSTANT_FILES_PER_SECOND, 2)
    cpu_secs = round(symbol_total / SHORT_CARD_CPU_SYMBOLS_PER_SECOND, 2)
    gpu_secs = round(symbol_total / SHORT_CARD_GPU_SYMBOLS_PER_SECOND, 2)
    db_bytes = (checked_files * EST_BASE_BYTES_PER_FILE) + (
        symbol_total * EST_VECTOR_BYTES_PER_SYMBOL
    )
    return IndexingEstimate(
        total_files=checked_files,
        estimated_symbols=symbol_total,
        instant_est_seconds=instant_secs,
        short_card_cpu_est_seconds=cpu_secs,
        short_card_gpu_est_seconds=gpu_secs,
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
    """Render an explicit mode menu showing estimated times and disk impact."""
    est_mb = estimate.estimated_db_bytes / (1024 * 1024)
    return "\n".join(
        (
            f"Found {estimate.total_files} files "
            f"(~{estimate.estimated_symbols} symbols, ~{est_mb:.1f} MB index):",
            f"  [1] Instant Mode (default): "
            f"{format_duration_label(estimate.instant_est_seconds)} "
            "— all 8 zoom levels + FTS5 search, 0 AI wait.",
            f"  [2] Short-Card AI Mode: Instant + semantic vectors "
            f"({format_duration_label(estimate.short_card_cpu_est_seconds)} CPU / "
            f"{format_duration_label(estimate.short_card_gpu_est_seconds)} GPU).",
        )
    )
