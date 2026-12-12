"""Pure token-budget packing primitives and deterministic prompt renderers."""

from magallan.domain.packing.context_packer import pack_context
from magallan.domain.packing.contracts import (
    DEFAULT_EDGE_RESERVE_RATIO,
    DEFAULT_MAX_PACK_EDGES,
    DEFAULT_SKELETON_RESERVE_RATIO,
    LocationPackResult,
    PackBudgetConfig,
    PackContextData,
    PackedPromptResult,
)
from magallan.domain.packing.renderers import (
    format_edge_line,
    format_skeleton_block,
    format_symbol_block,
    pack_code_locations,
    render_packed_context,
    render_packed_header,
)
from magallan.domain.packing.selection import (
    compute_non_overlapping_symbol_tokens,
    estimate_file_naive_tokens,
)

__all__ = [
    "DEFAULT_EDGE_RESERVE_RATIO",
    "DEFAULT_MAX_PACK_EDGES",
    "DEFAULT_SKELETON_RESERVE_RATIO",
    "LocationPackResult",
    "PackBudgetConfig",
    "PackContextData",
    "PackedPromptResult",
    "compute_non_overlapping_symbol_tokens",
    "estimate_file_naive_tokens",
    "format_edge_line",
    "format_skeleton_block",
    "format_symbol_block",
    "pack_code_locations",
    "pack_context",
    "render_packed_context",
    "render_packed_header",
]
