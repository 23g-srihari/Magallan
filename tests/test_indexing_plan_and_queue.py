"""Unit and SQLite tests for Step 7.1b indexing estimates and A-to-Z keyset streaming."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from magallan.adapters.storage import (
    SqliteEmbeddingQueue,
    SqliteIndexStore,
    SqliteVectorIndex,
)
from magallan.config import StorageError, load_settings
from magallan.domain.contracts import (
    FileSkeleton,
    ParsedFile,
    SymbolChunk,
    SymbolKind,
    SymbolVectorInput,
)
from magallan.domain.indexing import (
    IndexingMode,
    estimate_indexing_plan,
    format_duration_label,
    format_indexing_choice_prompt,
)

NOW = datetime(2026, 12, 13, 17, 30, 0, tzinfo=UTC)


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _make_parsed(file_path: str, symbol_names: tuple[str, ...]) -> ParsedFile:
    skel = FileSkeleton(
        file_path=file_path,
        language="python",
        file_hash=_sha(f"{file_path}:{','.join(symbol_names)}"),
        skeleton_text="\n".join(f"def {name}(): ..." for name in symbol_names),
        token_count=max(1, len(symbol_names) * 4),
        line_count=max(1, len(symbol_names) * 3),
        indexed_at=NOW,
    )
    chunks = tuple(
        SymbolChunk(
            symbol_id=f"{file_path}::{name}",
            symbol_key=f"{file_path}::{name}",
            file_path=file_path,
            language="python",
            kind=SymbolKind.FUNCTION,
            name=name,
            qualified_name=name,
            signature=f"def {name}() -> None:",
            body=f"def {name}() -> None:\n    pass\n",
            start_line=(idx * 3) + 1,
            end_line=(idx * 3) + 2,
            content_hash=_sha(f"{file_path}:{name}"),
            token_count=8,
        )
        for idx, name in enumerate(symbol_names)
    )
    return ParsedFile(file_skeleton=skel, symbols=chunks)


def _unit_vec(seed: float = 1.0) -> tuple[float, ...]:
    dims = [0.0] * 384
    dims[0] = seed
    return tuple(dims)


def test_estimate_indexing_plan_zero_small_and_million_file_scales() -> None:
    """Estimate 0, 150, and 1,000,000 files cleanly while rejecting invalid counts."""
    zero_est = estimate_indexing_plan(0)
    assert zero_est.total_files == 0
    assert zero_est.instant_est_seconds == 0.0
    assert zero_est.estimated_db_bytes == 0

    small_est = estimate_indexing_plan(150, estimated_symbols=1738)
    assert small_est.estimated_symbols == 1738
    assert 0.0 < small_est.instant_est_seconds < small_est.short_card_cpu_est_seconds
    assert small_est.short_card_gpu_est_seconds < small_est.short_card_cpu_est_seconds

    mega_est = estimate_indexing_plan(1_000_000)
    assert mega_est.estimated_symbols == 10_000_000
    assert mega_est.estimated_db_bytes > 1_000_000_000

    tiny_files = estimate_indexing_plan(10, total_source_bytes=5_000)
    large_files = estimate_indexing_plan(10, total_source_bytes=1_000_000)
    assert large_files.total_source_bytes == 1_000_000
    assert large_files.estimated_phase1_bytes > tiny_files.estimated_phase1_bytes * 50
    assert large_files.estimated_db_bytes > tiny_files.estimated_db_bytes * 40

    with pytest.raises(ValueError, match="total_files"):
        estimate_indexing_plan(-1)
    with pytest.raises(ValueError, match="total_files"):
        estimate_indexing_plan(True)
    assert IndexingMode.INSTANT.value == "instant"
    assert IndexingMode.SHORT_CARD_AI.value == "short_card_ai"
    assert IndexingMode.CLOUD.value == "cloud"


def test_format_indexing_choice_prompt_shows_clear_times_and_modes() -> None:
    """Format explicit Instant vs Short-Card AI choice menu with duration labels."""
    assert format_duration_label(0.4) == "<1s"
    assert format_duration_label(45.0) == "~45s"
    assert format_duration_label(185.0) == "~3m 5s"
    assert format_duration_label(7200.0) == "~2h"

    prompt = format_indexing_choice_prompt(estimate_indexing_plan(1000))
    assert "Instant Mode" in prompt
    assert "Short-Card AI Mode" in prompt
    assert "CPU" in prompt
    assert "GPU" in prompt


def test_sqlite_embedding_queue_keyset_drains_a_to_z_without_gaps_or_dupes(
    tmp_path: Path,
) -> None:
    """Drain mixed embedded/unembedded symbols in A-to-Z batches with 0 skips or dupes."""
    settings = load_settings()
    with SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store:
        store.bootstrap()
        store.upsert_parsed_file(_make_parsed("src/z_last.py", ("zeta",)))
        store.upsert_parsed_file(_make_parsed("src/café mod.py", ("alpha", "beta")))
        store.upsert_parsed_file(_make_parsed("src/a_first.py", ("init#part_1", "init#part_2")))
    with SqliteVectorIndex(tmp_path, settings=settings) as vec_store:
        vec_store.upsert_vectors(
            (SymbolVectorInput(symbol_id="src/café mod.py::alpha", values=_unit_vec()),)
        )

    with SqliteEmbeddingQueue(tmp_path, settings=settings) as queue:
        assert queue.count_unembedded_symbols() == 4
        drained: list[str] = []
        cursor = ""
        while True:
            batch = queue.fetch_unembedded_batch(after_symbol_id=cursor, limit=2)
            if not batch:
                break
            drained.extend(chunk.symbol_id for chunk in batch)
            cursor = batch[-1].symbol_id

    assert drained == [
        "src/a_first.py::init#part_1",
        "src/a_first.py::init#part_2",
        "src/café mod.py::beta",
        "src/z_last.py::zeta",
    ]


def test_sqlite_embedding_queue_handles_midstream_edits_and_empty_db(tmp_path: Path) -> None:
    """Catch mid-stream a.py resets cleanly and reject missing DB or invalid limits."""
    settings = load_settings()
    with pytest.raises(StorageError, match="does not exist"):
        SqliteEmbeddingQueue(tmp_path, settings=settings).count_unembedded_symbols()

    with SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store:
        store.bootstrap()
    with SqliteEmbeddingQueue(tmp_path, settings=settings) as queue:
        assert queue.count_unembedded_symbols() == 0
        assert queue.fetch_unembedded_batch(limit=10) == ()
        with pytest.raises(ValueError, match="limit"):
            queue.fetch_unembedded_batch(limit=0)
        with pytest.raises(ValueError, match="limit"):
            queue.fetch_unembedded_batch(limit=True)

    with SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store:
        store.upsert_parsed_file(_make_parsed("src/a.py", ("fn_a",)))
        store.upsert_parsed_file(_make_parsed("src/z.py", ("fn_z",)))
    with SqliteVectorIndex(tmp_path, settings=settings) as vec_store:
        vec_store.upsert_vectors(
            (
                SymbolVectorInput(symbol_id="src/a.py::fn_a", values=_unit_vec(1.0)),
                SymbolVectorInput(symbol_id="src/z.py::fn_z", values=_unit_vec(0.5)),
            )
        )
    with SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store:
        store.upsert_parsed_file(_make_parsed("src/a.py", ("fn_a_updated",)))

    with SqliteEmbeddingQueue(tmp_path, settings=settings) as queue:
        assert queue.count_unembedded_symbols() == 1
        pending = queue.fetch_unembedded_batch(after_symbol_id="", limit=10)
        assert [sym.symbol_id for sym in pending] == ["src/a.py::fn_a_updated"]
