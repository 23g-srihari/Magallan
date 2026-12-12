"""Pure domain contracts and renderers for Step 6.2 multi-zoom context."""

from magallan.domain.zoom.budget import is_test_file_path, validate_zoom_budget
from magallan.domain.zoom.contracts import (
    ChangeStatus,
    ChangesZoomBundle,
    FolderStat,
    FolderSummaryInput,
    GitChangesSnapshot,
    GitFileChange,
    GraphZoomBundle,
    HubTargetStat,
    LanguageStat,
    OverviewSummaryInput,
    ZoomDirection,
    ZoomRenderResult,
)
from magallan.domain.zoom.graph_and_changes import build_changes_zoom, build_graph_zoom
from magallan.domain.zoom.inspection import build_skeleton_zoom, build_symbol_zoom
from magallan.domain.zoom.overview import build_folder_overview, build_repo_overview

__all__ = [
    "ChangeStatus",
    "ChangesZoomBundle",
    "FolderStat",
    "FolderSummaryInput",
    "GitChangesSnapshot",
    "GitFileChange",
    "GraphZoomBundle",
    "HubTargetStat",
    "LanguageStat",
    "OverviewSummaryInput",
    "ZoomDirection",
    "ZoomRenderResult",
    "build_changes_zoom",
    "build_folder_overview",
    "build_graph_zoom",
    "build_repo_overview",
    "build_skeleton_zoom",
    "build_symbol_zoom",
    "is_test_file_path",
    "validate_zoom_budget",
]
