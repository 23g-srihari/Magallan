"""Immutable request, snapshot, and result contracts for Step 6.2 multi-zoom context."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import Field, model_validator

from magallan.config import MAX_PACK_TOKENS, MIN_PACK_TOKENS
from magallan.domain.contracts import (
    DependencyEdge,
    FileSkeleton,
    MagallanContract,
    SymbolChunk,
    require_strict_int,
)
from magallan.domain.contracts.base import require_non_blank


class ZoomDirection(StrEnum):
    """Supported graph traversal directions for dependency and impact zoom queries."""

    OUTGOING = "outgoing"
    INCOMING = "incoming"
    BOTH = "both"
    IMPACT = "impact"


class ChangeStatus(StrEnum):
    """Normalized git working-tree or commit status labels."""

    MODIFIED = "modified"
    ADDED = "added"
    DELETED = "deleted"
    RENAMED = "renamed"
    UNTRACKED = "untracked"


class LanguageStat(MagallanContract):
    """Aggregated file and line counts for one programming or markup language."""

    language: str
    file_count: int = Field(strict=True, ge=0)
    line_count: int = Field(strict=True, ge=0)


class FolderStat(MagallanContract):
    """Aggregated counts and representative highlights for one repository folder."""

    folder_path: str
    file_count: int = Field(strict=True, ge=0)
    symbol_count: int = Field(strict=True, ge=0)
    line_count: int = Field(strict=True, ge=0)
    languages: tuple[str, ...] = ()
    highlights: tuple[SymbolChunk, ...] = ()


class HubTargetStat(MagallanContract):
    """Most-referenced repository file with its incoming edge count and key symbols."""

    file_path: str
    incoming_edge_count: int = Field(strict=True, ge=0)
    symbols: tuple[SymbolChunk, ...] = ()


@dataclass(frozen=True)
class OverviewSummaryInput:
    """Aggregated repository statistics, docs, hubs, entrypoints, and folder rollups."""

    total_files: int = 0
    total_symbols: int = 0
    total_lines: int = 0
    language_stats: tuple[LanguageStat, ...] = ()
    doc_excerpts: tuple[FileSkeleton, ...] = ()
    hub_files: tuple[HubTargetStat, ...] = ()
    entrypoints: tuple[SymbolChunk, ...] = ()
    folder_stats: tuple[FolderStat, ...] = ()
    total_folder_count: int = 0


@dataclass(frozen=True)
class FolderSummaryInput:
    """Aggregated file, child-folder, symbol, and cross-boundary edge snapshot for one prefix."""

    folder_path: str
    file_count: int = 0
    symbol_count: int = 0
    line_count: int = 0
    language_stats: tuple[LanguageStat, ...] = ()
    child_folders: tuple[FolderStat, ...] = ()
    file_skeletons: tuple[FileSkeleton, ...] = ()
    key_symbols: tuple[SymbolChunk, ...] = ()
    external_incoming: tuple[DependencyEdge, ...] = ()
    external_outgoing: tuple[DependencyEdge, ...] = ()


@dataclass(frozen=True)
class GraphZoomBundle:
    """Bounded graph walk result containing outgoing, incoming, and inheritance edges."""

    target: str
    resolved_symbols: tuple[SymbolChunk, ...] = ()
    resolved_file: str | None = None
    outgoing_edges: tuple[DependencyEdge, ...] = ()
    incoming_edges: tuple[DependencyEdge, ...] = ()
    inheritance_edges: tuple[DependencyEdge, ...] = ()
    truncated_edges: int = 0


class GitFileChange(MagallanContract):
    """Changed file status and edited line spans extracted without raw diff bloat."""

    file_path: str
    status: ChangeStatus
    previous_path: str | None = None
    changed_line_spans: tuple[tuple[int, int], ...] = ()
    is_binary: bool = False


class GitChangesSnapshot(MagallanContract):
    """Immutable summary of working-tree or commit-range changes for Zoom 8."""

    is_git_repo: bool = True
    scope_label: str = "working-tree"
    has_commits: bool = True
    changes: tuple[GitFileChange, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class ChangesZoomBundle:
    """Cross-linked git changes mapped to overlapping indexed symbols and reverse callers."""

    snapshot: GitChangesSnapshot
    touched_symbols_by_file: Mapping[str, tuple[SymbolChunk, ...]] = field(default_factory=dict)
    impact_edges: tuple[DependencyEdge, ...] = ()


class ZoomRenderResult(MagallanContract):
    """Validated token-budgeted output contract shared across all 8 zoom levels."""

    zoom_level: int = Field(strict=True, ge=1, le=8)
    zoom_name: str
    target: str
    found: bool = Field(default=True, strict=True)
    rendered_text: str
    total_tokens: int = Field(strict=True, ge=0)
    max_tokens: int = Field(strict=True, ge=MIN_PACK_TOKENS, le=MAX_PACK_TOKENS)
    omitted_count: int = Field(default=0, strict=True, ge=0)

    @model_validator(mode="after")
    def _validate_zoom_budget(self) -> "ZoomRenderResult":
        require_non_blank(self.zoom_name, "zoom_name")
        require_strict_int(self.total_tokens, "total_tokens", minimum=0)
        if self.total_tokens > self.max_tokens:
            raise ValueError("total_tokens must not exceed max_tokens.")
        return self
