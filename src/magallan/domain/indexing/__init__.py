"""Pure indexing diff, ignore rules, scan contracts, and FTS5 query primitives."""

from magallan.domain.indexing.checkpoint import (
    CheckpointStatus,
    IndexingCheckpoint,
    complete_checkpoint,
    fail_checkpoint,
    pause_checkpoint,
    start_checkpoint,
)
from magallan.domain.indexing.ecosystem_profiles import EcosystemIgnoreProfile
from magallan.domain.indexing.fts_query import (
    FtsQueryPlan,
    build_fts_query_plan,
    extract_skeleton_line_hits,
    extract_symbol_line_hits,
    format_skeleton_fts_fields,
    format_symbol_fts_fields,
)
from magallan.domain.indexing.ignore_catalog import (
    ECOSYSTEM_IGNORE_PROFILES,
    has_project_manifest_name,
)
from magallan.domain.indexing.ignore_matcher import (
    IgnoreRule,
    classify_file_redundancy,
    matches_ignore_rules,
    parse_ignore_lines,
    should_prune_directory,
)
from magallan.domain.indexing.indexing_plan import (
    IndexingEstimate,
    IndexingMode,
    estimate_indexing_plan,
    format_duration_label,
    format_indexing_choice_prompt,
)
from magallan.domain.indexing.scan_contracts import (
    ScannedFileCandidate,
    WorkspaceScanResult,
    WorkspaceScanStats,
)
from magallan.domain.indexing.sync_diff import (
    FileSyncPlan,
    StoredSymbolSnapshot,
    SymbolLinePatch,
    plan_file_sync,
)

__all__ = [
    "ECOSYSTEM_IGNORE_PROFILES",
    "CheckpointStatus",
    "EcosystemIgnoreProfile",
    "FileSyncPlan",
    "FtsQueryPlan",
    "IgnoreRule",
    "IndexingCheckpoint",
    "IndexingEstimate",
    "IndexingMode",
    "ScannedFileCandidate",
    "StoredSymbolSnapshot",
    "SymbolLinePatch",
    "WorkspaceScanResult",
    "WorkspaceScanStats",
    "build_fts_query_plan",
    "classify_file_redundancy",
    "complete_checkpoint",
    "estimate_indexing_plan",
    "extract_skeleton_line_hits",
    "extract_symbol_line_hits",
    "fail_checkpoint",
    "format_duration_label",
    "format_indexing_choice_prompt",
    "format_skeleton_fts_fields",
    "format_symbol_fts_fields",
    "has_project_manifest_name",
    "matches_ignore_rules",
    "parse_ignore_lines",
    "pause_checkpoint",
    "plan_file_sync",
    "should_prune_directory",
    "start_checkpoint",
]
