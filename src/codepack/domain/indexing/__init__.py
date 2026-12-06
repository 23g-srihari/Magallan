"""Pure indexing diff, incremental sync planning, and FTS5 query primitives."""

from codepack.domain.indexing.fts_query import (
    FtsQueryPlan,
    build_fts_query_plan,
    extract_skeleton_line_hits,
    extract_symbol_line_hits,
    format_skeleton_fts_fields,
    format_symbol_fts_fields,
)
from codepack.domain.indexing.sync_diff import (
    FileSyncPlan,
    StoredSymbolSnapshot,
    SymbolLinePatch,
    plan_file_sync,
)

__all__ = [
    "FileSyncPlan",
    "FtsQueryPlan",
    "StoredSymbolSnapshot",
    "SymbolLinePatch",
    "build_fts_query_plan",
    "extract_skeleton_line_hits",
    "extract_symbol_line_hits",
    "format_skeleton_fts_fields",
    "format_symbol_fts_fields",
    "plan_file_sync",
]
