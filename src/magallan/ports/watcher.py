"""Abstract Protocol boundary for debounced live workspace file watching."""

from collections.abc import Callable, Sequence
from typing import Protocol, runtime_checkable


@runtime_checkable
class WorkspaceWatcher(Protocol):
    """Port watching workspace changes and delivering coalesced relative path batches."""

    def watch(
        self,
        on_batch: Callable[[Sequence[str]], None],
        *,
        stop_requested: Callable[[], bool] | None = None,
        debounce_ms: int | None = None,
    ) -> int: ...
