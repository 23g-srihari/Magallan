"""Immutable request and result contracts for Step 6.1 token-budget context packing."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from pydantic import Field, model_validator

from magallan.config import DEFAULT_MAX_TOKENS, MAX_PACK_TOKENS, MIN_PACK_TOKENS
from magallan.domain.contracts import (
    DependencyEdge,
    FileSkeleton,
    FtsSkeletonHit,
    MagallanContract,
    PackedContext,
    SearchHit,
    require_strict_int,
)
from magallan.domain.contracts.base import require_finite_score, require_non_blank

DEFAULT_SKELETON_RESERVE_RATIO = 0.25
DEFAULT_EDGE_RESERVE_RATIO = 0.10
MAX_TOTAL_RESERVE_RATIO = 0.80
DEFAULT_MAX_PACK_EDGES = 12


class PackBudgetConfig(MagallanContract):
    """Budget allocation rules governing symbol, skeleton, edge, and fallback packing."""

    max_tokens: int = Field(
        default=DEFAULT_MAX_TOKENS,
        strict=True,
        ge=MIN_PACK_TOKENS,
        le=MAX_PACK_TOKENS,
    )
    skeleton_reserve_ratio: float = Field(default=DEFAULT_SKELETON_RESERVE_RATIO, ge=0.0, le=0.70)
    edge_reserve_ratio: float = Field(default=DEFAULT_EDGE_RESERVE_RATIO, ge=0.0, le=0.50)
    max_edges: int = Field(default=DEFAULT_MAX_PACK_EDGES, strict=True, ge=0)
    allow_oversized_fallback: bool = Field(default=True, strict=True)

    @model_validator(mode="after")
    def _validate_reserve_ratios(self) -> "PackBudgetConfig":
        require_finite_score(self.skeleton_reserve_ratio)
        require_finite_score(self.edge_reserve_ratio)
        if self.skeleton_reserve_ratio + self.edge_reserve_ratio > MAX_TOTAL_RESERVE_RATIO:
            raise ValueError("skeleton_reserve_ratio + edge_reserve_ratio must not exceed 0.80.")
        return self


@dataclass(frozen=True)
class PackContextData:
    """Immutable candidate snapshot passed into the pure domain context packer."""

    search_hits: tuple[SearchHit, ...] = ()
    skeletons_by_path: Mapping[str, FileSkeleton] = field(default_factory=dict)
    edges_by_file: Mapping[str, tuple[DependencyEdge, ...]] = field(default_factory=dict)
    skeleton_hits: tuple[FtsSkeletonHit, ...] = ()
    full_file_tokens_by_path: Mapping[str, int] = field(default_factory=dict)


class LocationPackResult(MagallanContract):
    """Token-budgeted exact line-location output for repo-wide symbol/token matches."""

    query: str
    rendered_text: str
    included_count: int = Field(strict=True, ge=0)
    omitted_count: int = Field(strict=True, ge=0)
    total_tokens: int = Field(strict=True, ge=0)
    max_tokens: int = Field(strict=True, ge=1)

    @model_validator(mode="after")
    def _validate_location_pack(self) -> "LocationPackResult":
        require_non_blank(self.query, "query")
        require_strict_int(self.total_tokens, "total_tokens", minimum=0)
        if self.total_tokens > self.max_tokens:
            raise ValueError("total_tokens must not exceed max_tokens.")
        return self


@dataclass(frozen=True)
class PackedPromptResult:
    """Combined validated PackedContext contract and deterministic prompt markdown text."""

    packed: PackedContext
    rendered_text: str
