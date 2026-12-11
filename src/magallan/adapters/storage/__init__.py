"""SQLite storage adapters implementing Magallan IndexStore and VectorIndex boundaries."""

from magallan.adapters.storage.schema import SCHEMA_VERSION
from magallan.adapters.storage.sqlite_store import SqliteIndexStore
from magallan.adapters.storage.sqlite_vector_store import SqliteVectorIndex

__all__ = ["SCHEMA_VERSION", "SqliteIndexStore", "SqliteVectorIndex"]
