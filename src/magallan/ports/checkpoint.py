"""Abstract Protocol boundary for persistent pause/resume indexing checkpoints."""

from typing import Protocol, runtime_checkable

from magallan.domain.indexing.checkpoint import IndexingCheckpoint


@runtime_checkable
class CheckpointStore(Protocol):
    """Port reading, saving, and clearing durable indexing checkpoints."""

    def load_checkpoint(self) -> IndexingCheckpoint | None: ...

    def save_checkpoint(self, checkpoint: IndexingCheckpoint) -> None: ...

    def clear_checkpoint(self) -> bool: ...
