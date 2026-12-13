"""Abstract Protocol boundary for safe, ignore-aware workspace file discovery."""

from typing import Protocol, runtime_checkable

from magallan.domain.indexing.scan_contracts import WorkspaceScanResult


@runtime_checkable
class WorkspaceScanner(Protocol):
    """Port discovering indexable source files while pruning bloat and secrets."""

    def scan(self) -> WorkspaceScanResult: ...
