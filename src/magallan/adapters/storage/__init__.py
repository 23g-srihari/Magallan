"""SQLite storage adapters implementing Magallan IndexStore, VectorIndex, and Zoom readers."""

from magallan.adapters.storage.app_data import (
    find_prunable_workspaces,
    list_stored_workspaces,
    prune_stored_workspaces,
    read_workspace_config_snapshot,
    read_workspace_record,
    resolve_global_indexes_root,
    resolve_workspace_storage_settings,
)
from magallan.adapters.storage.job_lock import WorkspaceJobLock, is_workspace_job_active
from magallan.adapters.storage.schema import SCHEMA_VERSION
from magallan.adapters.storage.sqlite_checkpoint import SqliteCheckpointStore
from magallan.adapters.storage.sqlite_compact import compact_sqlite_db, should_auto_compact_db
from magallan.adapters.storage.sqlite_embedding_queue import SqliteEmbeddingQueue
from magallan.adapters.storage.sqlite_recovery import (
    create_db_backup,
    recover_db_safely,
    repair_sqlite_non_destructive,
    resolve_backup_path,
    restore_db_from_backup,
    verify_backup_snapshot,
)
from magallan.adapters.storage.sqlite_store import SqliteIndexStore
from magallan.adapters.storage.sqlite_vector_store import SqliteVectorIndex
from magallan.adapters.storage.sqlite_zoom_reader import SqliteZoomReader

__all__ = [
    "SCHEMA_VERSION",
    "SqliteCheckpointStore",
    "SqliteEmbeddingQueue",
    "SqliteIndexStore",
    "SqliteVectorIndex",
    "SqliteZoomReader",
    "WorkspaceJobLock",
    "compact_sqlite_db",
    "create_db_backup",
    "find_prunable_workspaces",
    "is_workspace_job_active",
    "list_stored_workspaces",
    "prune_stored_workspaces",
    "read_workspace_config_snapshot",
    "read_workspace_record",
    "recover_db_safely",
    "repair_sqlite_non_destructive",
    "resolve_backup_path",
    "resolve_global_indexes_root",
    "resolve_workspace_storage_settings",
    "restore_db_from_backup",
    "should_auto_compact_db",
    "verify_backup_snapshot",
]
