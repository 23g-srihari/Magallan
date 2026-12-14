"""Tests for file watcher, incremental sync, and SQLite recovery."""

import sqlite3
import threading
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.filesystem import DebouncedWorkspaceWatcher, filter_watchable_paths
from magallan.adapters.storage import (
    SqliteIndexStore,
    create_db_backup,
    repair_sqlite_non_destructive,
    resolve_backup_path,
)
from magallan.app import IndexingDependencies, IndexingService
from magallan.domain.contracts import IndexStatusReason
from magallan.domain.indexing import (
    FileChangeKind,
    IncrementalSyncResult,
    IndexingMode,
    RawFileEvent,
    RecoveryMethod,
    coalesce_file_events,
    should_watch_relative_path,
)
from magallan.errors import StorageError

NOW = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)


class _FakeEmbedBackend:
    def passage_embed(self, texts: Any, **_kwargs: Any) -> list[list[float]]:
        batch = list(texts)
        return [[1.0 if idx == 0 else 0.0 for idx in range(384)] for _ in batch]

    def query_embed(self, query: Any, **_kwargs: Any) -> list[list[float]]:
        _ = query
        return [[1.0 if idx == 0 else 0.0 for idx in range(384)]]


def _make_fake_embedder(captured_texts: list[str]) -> Any:
    def _factory(settings: Any, _probe: Any) -> FastEmbedAdapter:
        class _CapturingBackend(_FakeEmbedBackend):
            def passage_embed(self, texts: Any, **kwargs: Any) -> list[list[float]]:
                batch = list(texts)
                captured_texts.extend(batch)
                return super().passage_embed(batch, **kwargs)

        return FastEmbedAdapter(settings, model_factory=lambda **_m: _CapturingBackend())

    return _factory


def test_coalesce_and_should_watch_filters_noise_and_keeps_source() -> None:
    """Coalesce duplicate events and reject dependency, build, secret, and lock paths."""
    events = [
        RawFileEvent(relative_path="src/a.py", kind=FileChangeKind.DELETED),
        RawFileEvent(relative_path="src/a.py", kind=FileChangeKind.ADDED),
        RawFileEvent(relative_path="src/b.py", kind=FileChangeKind.MODIFIED),
        RawFileEvent(relative_path="src/a.py", kind=FileChangeKind.MODIFIED),
    ]
    assert coalesce_file_events(events) == ("src/a.py", "src/b.py")
    assert coalesce_file_events([]) == ()

    rejected = (
        "node_modules/pkg/index.js",
        ".next/server/app.js",
        ".angular/cache/17.0/vite/deps.js",
        ".venv/Lib/site.py",
        ".git/HEAD",
        ".magallan/index.db",
        ".env.local",
        "package-lock.json",
        ".magallanignore",
        "dist/bundle.js",
    )
    for rel_path in rejected:
        assert should_watch_relative_path(rel_path) is False
    for kept in ("src/app.py", "src/build/step.py", "app/page.tsx"):
        assert should_watch_relative_path(kept) is True


def test_filter_watchable_paths_respects_magallanignore_and_traversal(tmp_path: Path) -> None:
    """Reject out-of-workspace paths and honor custom .magallanignore rules."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "ok.py").write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")
    (tmp_path / "secret_gen").mkdir()
    (tmp_path / "secret_gen" / "gen.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".magallanignore").write_text("secret_gen/\n", encoding="utf-8")

    outside = tmp_path.parent / "outside_escape.py"
    filtered = filter_watchable_paths(
        tmp_path,
        [
            tmp_path / "src" / "ok.py",
            outside,
            "secret_gen/gen.py",
            "node_modules/dep/index.js",
        ],
    )
    assert filtered == ("src/ok.py",)


def test_debounced_watcher_detects_create_edit_delete_and_ignores_noise(tmp_path: Path) -> None:
    """Detect live create/edit/delete cycles in polling fallback while ignoring node_modules."""
    (tmp_path / "src").mkdir()
    (tmp_path / "node_modules").mkdir()
    seen_batches: list[tuple[str, ...]] = []
    batch_ready = threading.Event()
    stop_flag = threading.Event()

    watcher = DebouncedWorkspaceWatcher(tmp_path, poll_interval_ms=20, prefer_watchfiles=False)

    def _on_batch(paths: tuple[str, ...]) -> None:
        seen_batches.append(paths)
        batch_ready.set()

    worker = threading.Thread(
        target=watcher.watch,
        args=(_on_batch,),
        kwargs={"stop_requested": stop_flag.is_set, "debounce_ms": 30},
        daemon=True,
    )
    worker.start()
    try:
        time.sleep(0.06)
        (tmp_path / "node_modules" / "skip.js").write_text(
            "export const x = 1;\n", encoding="utf-8"
        )
        target = tmp_path / "src" / "live.py"
        target.write_text("def v1() -> int:\n    return 1\n", encoding="utf-8")
        assert batch_ready.wait(timeout=2.0)
        batch_ready.clear()

        target.write_text("def v2() -> int:\n    return 22\n", encoding="utf-8")
        assert batch_ready.wait(timeout=2.0)
        batch_ready.clear()

        target.unlink()
        assert batch_ready.wait(timeout=2.0)
    finally:
        stop_flag.set()
        worker.join(timeout=2.0)

    flattened = [rel for batch in seen_batches for rel in batch]
    assert "src/live.py" in flattened
    assert all("node_modules" not in rel for rel in flattened)


def test_incremental_sync_create_edit_skip_delete_binary_and_ai_embed(tmp_path: Path) -> None:
    """Sync created, edited, unchanged, binary, and deleted paths with optional AI embed."""
    (tmp_path / "src").mkdir()
    helper = tmp_path / "src" / "helper.py"
    calc = tmp_path / "src" / "calc.py"
    helper.write_text("def base() -> int:\n    return 10\n", encoding="utf-8")
    calc.write_text(
        "from helper import base\n\ndef run() -> int:\n    return base()\n", encoding="utf-8"
    )

    captured_texts: list[str] = []
    deps = IndexingDependencies(
        embedder_factory=_make_fake_embedder(captured_texts),
        free_bytes_fn=lambda: 50_000_000_000,
    )
    with IndexingService(tmp_path, deps=deps, clock=lambda: NOW) as svc:
        svc.index(IndexingMode.SHORT_CARD_AI)
        unchanged = svc.sync_paths(["src/calc.py"], mode=IndexingMode.SHORT_CARD_AI)
        assert unchanged.skipped_unchanged_files == 1
        assert unchanged.parsed_files == 0

        calc.write_text(
            "from helper import base\n\ndef run_v2() -> int:\n    return base() + 1\n",
            encoding="utf-8",
        )
        updated = svc.sync_paths(["src/calc.py"], mode=IndexingMode.SHORT_CARD_AI)
        assert updated.parsed_files == 1
        assert updated.embedded_symbols >= 1
        assert any("run_v2" in text for text in captured_texts)

        bin_path = tmp_path / "src" / "bin_stub.py"
        bin_path.write_bytes(b"def b():\x00pass\n")
        binary_res = svc.sync_paths(["src/bin_stub.py"])
        assert binary_res.deleted_files == 1

        calc.unlink()
        del_res = svc.sync_paths(["src/calc.py"])
        assert del_res.deleted_files == 1

    with closing(SqliteIndexStore(tmp_path)) as store:
        assert store.get_file_skeleton("src/calc.py") is None
        assert store.get_file_skeleton("src/helper.py") is not None


def test_watch_method_dispatches_sync_paths_and_stops(tmp_path: Path) -> None:
    """Wire IndexingService.watch callback to sync_paths and return emitted batch count."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "one.py").write_text("def one() -> int:\n    return 1\n", encoding="utf-8")
    recorded: list[IncrementalSyncResult] = []

    class _StubWatcher:
        def watch(
            self, on_batch: Any, *, stop_requested: Any = None, debounce_ms: int | None = None
        ) -> int:
            _ = (stop_requested, debounce_ms)
            on_batch(("src/one.py",))
            return 1

    deps = IndexingDependencies(watcher=_StubWatcher(), free_bytes_fn=lambda: 50_000_000_000)
    with IndexingService(tmp_path, deps=deps, clock=lambda: NOW) as svc:
        batches = svc.watch(mode=IndexingMode.INSTANT, on_sync=recorded.append)
    assert batches == 1
    assert len(recorded) == 1
    assert recorded[0].parsed_files == 1


def test_sqlite_backup_and_three_tier_non_destructive_recovery(tmp_path: Path) -> None:
    """Verify healthy check, in-place FTS5 rebuild, .bak restore, and fresh fallback."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "alpha.py").write_text(
        "def alpha_fn() -> int:\n    return 7\n", encoding="utf-8"
    )
    (tmp_path / "src" / "beta.py").write_text(
        "def beta_fn() -> int:\n    return 9\n", encoding="utf-8"
    )

    deps = IndexingDependencies(
        embedder_factory=_make_fake_embedder([]),
        free_bytes_fn=lambda: 50_000_000_000,
    )
    with IndexingService(tmp_path, deps=deps, clock=lambda: NOW) as svc:
        svc.index(IndexingMode.SHORT_CARD_AI)
        assert svc.recover_index().method == RecoveryMethod.HEALTHY
        backup_path = svc.create_backup()
        assert backup_path == resolve_backup_path(tmp_path)
        assert backup_path.is_file()

    with pytest.raises(StorageError):
        create_db_backup(tmp_path, free_bytes_fn=lambda: 100)

    db_path = tmp_path / ".magallan" / "index.db"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("DROP TABLE symbols_fts")
        conn.commit()

    tier1 = repair_sqlite_non_destructive(tmp_path, clock=lambda: NOW)
    assert tier1.method == RecoveryMethod.REPAIRED_IN_PLACE
    assert tier1.preserved_vectors is True
    with closing(SqliteIndexStore(tmp_path)) as store:
        health = store.bootstrap()
        assert health.embedded_symbols >= 2
        assert any(hit.symbol.name == "alpha_fn" for hit in store.search_symbols_fts("alpha_fn"))

    db_path.write_bytes(b"not-a-valid-sqlite-header")
    tier2 = repair_sqlite_non_destructive(tmp_path, clock=lambda: NOW)
    assert tier2.method == RecoveryMethod.RESTORED_BACKUP
    assert tier2.preserved_vectors is True
    with closing(SqliteIndexStore(tmp_path)) as store:
        assert store.bootstrap().total_files == 2

    db_path.write_bytes(b"corrupt-db")
    backup_path.write_bytes(b"corrupt-backup")
    tier3 = repair_sqlite_non_destructive(tmp_path, clock=lambda: NOW)
    assert tier3.method == RecoveryMethod.REBUILT_FRESH
    assert tier3.preserved_vectors is False
    with closing(SqliteIndexStore(tmp_path)) as store:
        fresh = store.bootstrap()
        assert fresh.total_files == 0
        assert fresh.is_healthy is True
        assert fresh.status_reason == IndexStatusReason.HEALTHY
