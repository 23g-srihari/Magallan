"""Abstract Protocol boundary for local index database lifecycle and health."""

from typing import Protocol, runtime_checkable

from codepack.domain.contracts import IndexHealth


@runtime_checkable
class IndexStore(Protocol):
    """Port governing database initialization, health checks, and clean handle release."""

    def bootstrap(self) -> IndexHealth: ...

    def health(self) -> IndexHealth: ...

    def close(self) -> None: ...
