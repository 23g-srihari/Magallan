"""Pure line-shift diff planning separating symbol reuse from DB mutation."""

from pydantic import Field

from codepack.domain.contracts import (
    CodePackContract,
    ParsedFile,
    SymbolChunk,
    normalize_repo_path,
)


class StoredSymbolSnapshot(CodePackContract):
    """Minimal stored symbol state needed to diff incoming AST chunks cleanly."""

    symbol_id: str
    symbol_key: str
    start_line: int = Field(strict=True, ge=1)
    end_line: int = Field(strict=True, ge=1)
    content_hash: str
    parent_symbol_id: str | None = None
    part_index: int | None = Field(default=None, strict=True, ge=1)
    part_count: int | None = Field(default=None, strict=True, ge=1)
    is_partial: bool = False
    is_embedded: bool = False


class SymbolLinePatch(CodePackContract):
    """Line-span and chunk-metadata update preserving an existing symbol embedding."""

    symbol_id: str
    start_line: int = Field(strict=True, ge=1)
    end_line: int = Field(strict=True, ge=1)
    parent_symbol_id: str | None = None
    part_index: int | None = Field(default=None, strict=True, ge=1)
    part_count: int | None = Field(default=None, strict=True, ge=1)
    is_partial: bool = False


class FileSyncPlan(CodePackContract):
    """Immutable diff plan detailing exact symbol inserts, shifts, and deletes."""

    file_path: str
    file_unchanged: bool
    unchanged_symbol_ids: tuple[str, ...] = ()
    shifted_symbols: tuple[SymbolLinePatch, ...] = ()
    upserted_symbols: tuple[SymbolChunk, ...] = ()
    deleted_symbol_ids: tuple[str, ...] = ()
    embedding_queue_ids: tuple[str, ...] = ()


def _matches_content_signature(stored: StoredSymbolSnapshot, incoming: SymbolChunk) -> bool:
    return stored.content_hash == incoming.content_hash and stored.symbol_key == incoming.symbol_key


def _matches_span_metadata(stored: StoredSymbolSnapshot, incoming: SymbolChunk) -> bool:
    return (
        stored.start_line == incoming.start_line
        and stored.end_line == incoming.end_line
        and stored.parent_symbol_id == incoming.parent_symbol_id
        and stored.part_index == incoming.part_index
        and stored.part_count == incoming.part_count
        and stored.is_partial == incoming.is_partial
    )


def plan_file_sync(
    existing_file_hash: str | None,
    stored_symbols: tuple[StoredSymbolSnapshot, ...],
    incoming: ParsedFile,
) -> FileSyncPlan:
    """Compute a deterministic line-shift diff between stored symbol snapshots and ParsedFile."""
    file_path = normalize_repo_path(incoming.file_skeleton.file_path)
    if existing_file_hash is not None and existing_file_hash == incoming.file_skeleton.file_hash:
        return FileSyncPlan(
            file_path=file_path,
            file_unchanged=True,
            unchanged_symbol_ids=tuple(snap.symbol_id for snap in stored_symbols),
            embedding_queue_ids=tuple(
                snap.symbol_id for snap in stored_symbols if not snap.is_embedded
            ),
        )

    stored_by_id = {snap.symbol_id: snap for snap in stored_symbols}
    incoming_ids = {symbol.symbol_id for symbol in incoming.symbols}
    unchanged_ids: list[str] = []
    shifted_patches: list[SymbolLinePatch] = []
    upserted_chunks: list[SymbolChunk] = []
    embedding_queue: list[str] = []

    for symbol in incoming.symbols:
        stored = stored_by_id.get(symbol.symbol_id)
        if stored is not None and _matches_content_signature(stored, symbol):
            if _matches_span_metadata(stored, symbol):
                unchanged_ids.append(symbol.symbol_id)
            else:
                shifted_patches.append(
                    SymbolLinePatch(
                        symbol_id=symbol.symbol_id,
                        start_line=symbol.start_line,
                        end_line=symbol.end_line,
                        parent_symbol_id=symbol.parent_symbol_id,
                        part_index=symbol.part_index,
                        part_count=symbol.part_count,
                        is_partial=symbol.is_partial,
                    )
                )
            if not stored.is_embedded:
                embedding_queue.append(symbol.symbol_id)
        else:
            upserted_chunks.append(symbol)
            embedding_queue.append(symbol.symbol_id)

    deleted_ids = tuple(
        snap.symbol_id for snap in stored_symbols if snap.symbol_id not in incoming_ids
    )
    return FileSyncPlan(
        file_path=file_path,
        file_unchanged=False,
        unchanged_symbol_ids=tuple(unchanged_ids),
        shifted_symbols=tuple(shifted_patches),
        upserted_symbols=tuple(upserted_chunks),
        deleted_symbol_ids=deleted_ids,
        embedding_queue_ids=tuple(embedding_queue),
    )
