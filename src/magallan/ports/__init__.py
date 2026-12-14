"""Pure Protocol interfaces defining external Magallan system boundaries."""

from magallan.ports.checkpoint import CheckpointStore
from magallan.ports.embedder import Embedder
from magallan.ports.indexing_queue import SymbolEmbeddingQueue
from magallan.ports.parsing import CodeParser
from magallan.ports.reranker import Reranker
from magallan.ports.scanner import WorkspaceScanner
from magallan.ports.storage import IndexStore
from magallan.ports.tokens import TokenCounter
from magallan.ports.vectors import VectorIndex
from magallan.ports.watcher import WorkspaceWatcher
from magallan.ports.zoom import GitChangeReader, ZoomIndexReader

__all__ = [
    "CheckpointStore",
    "CodeParser",
    "Embedder",
    "GitChangeReader",
    "IndexStore",
    "Reranker",
    "SymbolEmbeddingQueue",
    "TokenCounter",
    "VectorIndex",
    "WorkspaceScanner",
    "WorkspaceWatcher",
    "ZoomIndexReader",
]
