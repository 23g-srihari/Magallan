"""Unit and SQLite persistence tests for Step 7.1c pause/resume checkpointing."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from magallan.adapters.storage import SqliteCheckpointStore, SqliteIndexStore
from magallan.config import StorageError, load_settings
from magallan.domain.indexing import (
    CheckpointStatus,
    IndexingCheckpoint,
    IndexingMode,
    complete_checkpoint,
    fail_checkpoint,
    pause_checkpoint,
    start_checkpoint,
)

T0 = datetime(2026, 12, 13, 17, 45, 0, tzinfo=UTC)
T1 = datetime(2026, 12, 13, 17, 46, 0, tzinfo=UTC)


def test_checkpoint_progress_pct_empty_clamped_and_utc_validation() -> None:
    """Reject naive datetimes and clamp progress percentages safely on empty/grown repos."""
    with pytest.raises(ValueError, match="timezone-aware"):
        IndexingCheckpoint(updated_at=T0.replace(tzinfo=None))

    empty_idle = IndexingCheckpoint(status=CheckpointStatus.IDLE, updated_at=T0)
    assert empty_idle.progress_pct() == 0.0
    assert empty_idle.can_resume() is False

    empty_done = empty_idle.model_copy(update={"status": CheckpointStatus.COMPLETED})
    assert empty_done.progress_pct() == 100.0

    grown = IndexingCheckpoint(
        mode=IndexingMode.SHORT_CARD_AI,
        status=CheckpointStatus.PAUSED,
        phase=2,
        embedded_symbols=120,
        total_symbols=100,
        updated_at=T0,
    )
    assert grown.progress_pct() == 100.0


def test_checkpoint_transitions_pause_idempotency_crash_upgrade_and_cursor_reset() -> None:
    """Verify crash resume, repeated pause idempotency, mode upgrade, and cursor resets."""
    running = start_checkpoint(
        IndexingMode.SHORT_CARD_AI, total_files=100, total_symbols=500, updated_at=T0
    )
    assert running.can_resume() is True

    mid = running.model_copy(
        update={
            "phase": 2,
            "last_file_path": "src/café mod.py",
            "last_symbol_id": "src/café mod.py::fn#part_1",
            "processed_files": 100,
            "embedded_symbols": 250,
        }
    )
    paused = pause_checkpoint(mid, updated_at=T1, note="user paused")
    assert paused.status == CheckpointStatus.PAUSED
    assert paused.progress_pct() == 50.0
    assert pause_checkpoint(paused, updated_at=T1) == paused
    assert paused.resolve_resume_symbol_cursor() == "src/café mod.py::fn#part_1"
    assert paused.resolve_resume_symbol_cursor(vectors_reset=True) == ""

    failed = fail_checkpoint(paused, updated_at=T1, note="disk low")
    assert failed.status == CheckpointStatus.FAILED
    assert failed.can_resume() is True

    instant_done = complete_checkpoint(
        start_checkpoint(IndexingMode.INSTANT, total_files=50, updated_at=T0),
        updated_at=T1,
    )
    assert instant_done.can_resume(IndexingMode.INSTANT) is False
    assert instant_done.can_resume(IndexingMode.SHORT_CARD_AI) is True


def test_sqlite_checkpoint_roundtrip_unicode_clear_missing_and_corrupt_recovery(
    tmp_path: Path,
) -> None:
    """Persist, reload, and clear checkpoints in SQLite meta while handling missing/corrupt DB."""
    settings = load_settings()
    with SqliteCheckpointStore(tmp_path, settings=settings) as store:
        assert store.load_checkpoint() is None
        assert store.clear_checkpoint() is False
        with pytest.raises(StorageError, match="does not exist"):
            store.save_checkpoint(
                start_checkpoint(IndexingMode.INSTANT, total_files=1, updated_at=T0)
            )

    with SqliteIndexStore(tmp_path, settings=settings, clock=lambda: T0) as index_store:
        index_store.bootstrap()

    cp = IndexingCheckpoint(
        mode=IndexingMode.SHORT_CARD_AI,
        status=CheckpointStatus.PAUSED,
        phase=2,
        last_file_path="src/café mod.py",
        last_symbol_id="src/café mod.py::pay#part_2",
        processed_files=10,
        total_files=10,
        embedded_symbols=42,
        total_symbols=100,
        updated_at=T1,
        note="laptop closed",
    )
    with SqliteCheckpointStore(tmp_path, settings=settings) as store:
        store.save_checkpoint(cp)
        loaded = store.load_checkpoint()
        assert loaded == cp
        assert store.clear_checkpoint() is True
        assert store.load_checkpoint() is None
        assert store.clear_checkpoint() is False

    db_file = tmp_path / settings.db_relative_path
    with closing(sqlite3.connect(db_file)) as raw_conn:
        raw_conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('indexing_checkpoint', '{bad_json')"
        )
        raw_conn.commit()
    with (
        SqliteCheckpointStore(tmp_path, settings=settings) as store,
        pytest.raises(StorageError, match="Corrupt indexing checkpoint"),
    ):
        store.load_checkpoint()
