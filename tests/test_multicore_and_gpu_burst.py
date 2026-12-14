"""Tests for Step 7.4 multi-core Phase 1 batching, CPU ONNX tuning, GPU burst, and Peak RSS."""

import ctypes
import threading
import time
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from magallan.adapters.embeddings import (
    FastEmbedAdapter,
    GpuProbeResult,
    probe_gpu_execution_provider,
)
from magallan.adapters.storage import SqliteEmbeddingQueue, SqliteIndexStore
from magallan.app import IndexingDependencies, IndexingService
from magallan.config import load_settings
from magallan.domain.contracts import (
    FileSkeleton,
    ParsedFile,
    ParseDiagnostics,
    SymbolChunk,
    SymbolKind,
)
from magallan.domain.indexing import (
    DEFAULT_PHASE1_BATCH_SIZE,
    TARGET_PEAK_RSS_MB,
    CheckpointStatus,
    IndexingMode,
    IndexingProgress,
    compute_phase1_worker_count,
    compute_saturated_onnx_threads,
)
from magallan.domain.tokenization import compute_file_hash
from magallan.errors import ParsingError

NOW = datetime(2026, 12, 14, 15, 0, 0, tzinfo=UTC)


class _WinMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _read_peak_rss_mb() -> float:
    counters = _WinMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.K32GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_WinMemoryCounters),
        wintypes.DWORD,
    ]
    handle = kernel32.GetCurrentProcess()
    kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
    return float(counters.PeakWorkingSetSize) / (1024.0 * 1024.0)


class _FakeCodeParser:
    def __init__(self, *, slow_prefix: str = "", fail_name: str = "") -> None:
        self._slow_prefix = slow_prefix
        self._fail_name = fail_name
        self.thread_names: set[str] = set()
        self.parse_calls: list[str] = []
        self._lock = threading.Lock()

    def supported_languages(self) -> frozenset[str]:
        return frozenset({"python"})

    def parse_file(self, file_path: str, raw_bytes: bytes, indexed_at: datetime) -> ParsedFile:
        with self._lock:
            self.thread_names.add(threading.current_thread().name)
            self.parse_calls.append(file_path)
        if self._fail_name and file_path.endswith(self._fail_name):
            raise ParsingError(f"Injected parse failure on {file_path}")
        if self._slow_prefix and file_path.startswith(self._slow_prefix):
            time.sleep(0.015)
        body = raw_bytes.decode("utf-8")
        sym_name = Path(file_path).stem
        content_hash = compute_file_hash(raw_bytes)
        chunk = SymbolChunk(
            symbol_id=f"{file_path}::{sym_name}",
            file_path=file_path,
            language="python",
            kind=SymbolKind.FUNCTION,
            name=sym_name,
            qualified_name=sym_name,
            signature=f"def {sym_name}() -> int:",
            body=body,
            start_line=1,
            end_line=max(1, len(body.splitlines())),
            content_hash=content_hash,
            token_count=max(1, len(body.split())),
        )
        skel = FileSkeleton(
            file_path=file_path,
            language="python",
            file_hash=content_hash,
            skeleton_text=f"def {sym_name}() -> int: ...",
            token_count=6,
            line_count=max(1, len(body.splitlines())),
            indexed_at=indexed_at,
        )
        return ParsedFile(
            file_skeleton=skel,
            symbols=(chunk,),
            edges=(),
            diagnostics=ParseDiagnostics(),
        )


def test_worker_and_onnx_thread_scaling_bounds() -> None:
    """Bypass pool on tiny repos and cap workers and ONNX threads safely."""
    assert DEFAULT_PHASE1_BATCH_SIZE == 64
    assert compute_phase1_worker_count(16, 0) == 1
    assert compute_phase1_worker_count(16, 16) == 1
    assert compute_phase1_worker_count(None, 200) == 1
    assert compute_phase1_worker_count(1, 200) == 1
    assert compute_phase1_worker_count(4, 200) == 2
    assert compute_phase1_worker_count(8, 200) == 4
    assert compute_phase1_worker_count(32, 200) == 6

    assert compute_saturated_onnx_threads(None) == 2
    assert compute_saturated_onnx_threads(1) == 1
    assert compute_saturated_onnx_threads(4) == 2
    assert compute_saturated_onnx_threads(8) == 4
    assert compute_saturated_onnx_threads(16) == 8
    assert compute_saturated_onnx_threads(32) == 8


def test_sqlite_batch_upsert_atomic_and_hash_map_lookup(tmp_path: Path) -> None:
    """Commit batch upserts in one transaction and fetch hash map in one query."""
    parser = _FakeCodeParser()
    parsed_files = [
        parser.parse_file(
            f"src/m{idx}.py", f"def m{idx}() -> int:\n    return {idx}\n".encode(), NOW
        )
        for idx in range(5)
    ]
    with SqliteIndexStore(tmp_path, clock=lambda: NOW) as store:
        store.bootstrap()
        assert store.upsert_parsed_files_batch(()) == ()
        batch_res = store.upsert_parsed_files_batch(parsed_files)
        assert len(batch_res) == 5
        hash_map = store.get_file_hashes_map()
        assert len(hash_map) == 5
        assert hash_map["src/m0.py"] == parsed_files[0].file_skeleton.file_hash


def test_multicore_phase1_order_isolation_and_hash_skip(tmp_path: Path) -> None:
    """Keep A-to-Z checkpoint order under out-of-order completion and isolate errors."""
    (tmp_path / "src").mkdir()
    for idx in range(20):
        (tmp_path / "src" / f"f{idx:02d}.py").write_text(
            f"def fn_{idx}() -> int:\n    return {idx}\n", encoding="utf-8"
        )
    parser = _FakeCodeParser(slow_prefix="src/f0", fail_name="f05.py")
    deps = IndexingDependencies(
        parser=parser, workers=4, phase1_batch_size=6, free_bytes_fn=lambda: 50_000_000_000
    )
    with IndexingService(tmp_path, deps=deps, clock=lambda: NOW) as svc:
        run_one = svc.index(IndexingMode.INSTANT)
        assert run_one.parsed_files == 19
        assert run_one.failed_files == 1
        assert run_one.checkpoint.last_file_path == "src/f19.py"
        assert len(parser.thread_names) >= 2

        parser.parse_calls.clear()
        run_two = svc.index(IndexingMode.INSTANT)
        assert run_two.skipped_unchanged_files == 19
        assert parser.parse_calls == ["src/f05.py"]


def test_multicore_phase1_pause_mid_batch_and_resume(tmp_path: Path) -> None:
    """Pause cleanly between Phase 1 chunks and resume remaining files to completion."""
    (tmp_path / "src").mkdir()
    for idx in range(8):
        (tmp_path / "src" / f"p{idx}.py").write_text(
            f"def p{idx}() -> int:\n    return {idx}\n", encoding="utf-8"
        )
    chunk_seen = {"count": 0}
    parser = _FakeCodeParser()

    def _on_prog(ev: IndexingProgress) -> None:
        if ev.phase == 1:
            chunk_seen["count"] += 1

    deps = IndexingDependencies(
        parser=parser, workers=2, phase1_batch_size=3, free_bytes_fn=lambda: 50_000_000_000
    )
    with IndexingService(tmp_path, deps=deps, clock=lambda: NOW) as svc:
        paused_res = svc.index(
            IndexingMode.INSTANT,
            pause_requested=lambda: chunk_seen["count"] >= 1,
            on_progress=_on_prog,
        )
        assert paused_res.paused is True
        assert paused_res.checkpoint.status == CheckpointStatus.PAUSED
        assert paused_res.parsed_files == 3

        resumed_res = svc.resume()
        assert resumed_res.paused is False
        assert resumed_res.checkpoint.status == CheckpointStatus.COMPLETED
    with SqliteIndexStore(tmp_path) as store:
        assert len(store.list_indexed_files()) == 8


class _ConfigurableEmbedBackend:
    def __init__(
        self, batch_log: list[int] | None = None, *, fail_after_batch: int | None = None
    ) -> None:
        self._batch_log = batch_log
        self._fail_after_batch = fail_after_batch
        self._calls = 0

    def passage_embed(self, texts: Any, **_kw: Any) -> list[list[float]]:
        batch = list(texts)
        self._calls += 1
        if self._fail_after_batch is not None and self._calls > self._fail_after_batch:
            raise RuntimeError("CUDA out of memory")
        if self._batch_log is not None:
            self._batch_log.append(len(batch))
        return [[1.0 if i == 0 else 0.0 for i in range(384)] for _ in batch]

    def query_embed(self, query: Any, **_kw: Any) -> list[list[float]]:
        _ = query
        return [[1.0 if i == 0 else 0.0 for i in range(384)]]


def test_gpu_probe_closes_session_and_gpu_burst_uses_batch_32(tmp_path: Path) -> None:
    """Verify probe cleanup and 32-symbol batch bursts under GPU execution provider."""
    probe_models: list[Any] = []

    def _probe_factory(**_kw: Any) -> _ConfigurableEmbedBackend:
        backend = _ConfigurableEmbedBackend()
        probe_models.append(backend)
        return backend

    probe = probe_gpu_execution_provider(
        load_settings(),
        available_providers=("CUDAExecutionProvider",),
        model_factory=_probe_factory,
    )
    assert len(probe_models) == 1
    assert probe.is_gpu is True
    assert probe.batch_size == 32

    (tmp_path / "src").mkdir()
    for idx in range(35):
        (tmp_path / "src" / f"g{idx:02d}.py").write_text(
            f"def g{idx:02d}() -> int:\n    return {idx}\n", encoding="utf-8"
        )
    batch_sizes: list[int] = []
    deps = IndexingDependencies(
        parser=_FakeCodeParser(),
        gpu_probe_fn=lambda _cfg: GpuProbeResult(
            provider="CUDAExecutionProvider", batch_size=32, cpu_threads=4, is_gpu=True
        ),
        embedder_factory=lambda cfg, _p: FastEmbedAdapter(
            settings=cfg.model_copy(update={"embedding_batch_size": _p.batch_size}),
            model_factory=lambda **_m: _ConfigurableEmbedBackend(batch_sizes),
        ),
        free_bytes_fn=lambda: 50_000_000_000,
    )
    with IndexingService(tmp_path, deps=deps, clock=lambda: NOW) as svc:
        gpu_res = svc.index(IndexingMode.SHORT_CARD_AI)
    assert gpu_res.provider_used == "CUDAExecutionProvider"
    assert gpu_res.embedded_symbols == 35
    assert batch_sizes == [32, 3]


def test_gpu_burst_mid_run_oom_fails_over_cleanly_to_cpu_checkpoint(tmp_path: Path) -> None:
    """Recover seamlessly to CPU batch=4 from saved checkpoint when GPU hits OOM."""
    (tmp_path / "src").mkdir()
    for idx in range(36):
        (tmp_path / "src" / f"m{idx:02d}.py").write_text(
            f"def m{idx:02d}() -> int:\n    return {idx}\n", encoding="utf-8"
        )
    cpu_batches: list[int] = []

    def _dual_factory(cfg: Any, active_probe: GpuProbeResult) -> FastEmbedAdapter:
        backend = (
            _ConfigurableEmbedBackend(fail_after_batch=1)
            if active_probe.is_gpu
            else _ConfigurableEmbedBackend(cpu_batches)
        )
        return FastEmbedAdapter(
            settings=cfg.model_copy(update={"embedding_batch_size": active_probe.batch_size}),
            model_factory=lambda **_m: backend,
        )

    deps = IndexingDependencies(
        parser=_FakeCodeParser(),
        gpu_probe_fn=lambda _cfg: GpuProbeResult(
            provider="CUDAExecutionProvider", batch_size=32, cpu_threads=4, is_gpu=True
        ),
        embedder_factory=_dual_factory,
        free_bytes_fn=lambda: 50_000_000_000,
    )
    with IndexingService(tmp_path, deps=deps, clock=lambda: NOW) as svc:
        failover_res = svc.index(IndexingMode.SHORT_CARD_AI)

    assert failover_res.checkpoint.status == CheckpointStatus.COMPLETED
    assert failover_res.embedded_symbols == 36
    assert failover_res.provider_used == "CPUExecutionProvider"
    assert cpu_batches == [4]
    assert any("falling back to CPU" in msg for msg in failover_res.diagnostics)
    assert SqliteEmbeddingQueue(tmp_path).count_unembedded_symbols() == 0


def test_phase1_batched_multicore_peak_rss_stays_under_250mb(tmp_path: Path) -> None:
    """Verify multi-core batched indexing handles 150 files cleanly under 250 MB Peak RSS."""
    (tmp_path / "src").mkdir()
    for idx in range(150):
        (tmp_path / "src" / f"mod_{idx:03d}.py").write_text(
            f"def mod_{idx:03d}() -> int:\n    return {idx}\n", encoding="utf-8"
        )
    deps = IndexingDependencies(
        parser=_FakeCodeParser(),
        workers=4,
        phase1_batch_size=32,
        free_bytes_fn=lambda: 50_000_000_000,
    )
    with IndexingService(tmp_path, deps=deps, clock=lambda: NOW) as svc:
        run_res = svc.index(IndexingMode.INSTANT)
    peak_mb = _read_peak_rss_mb()
    assert run_res.parsed_files == 150
    assert run_res.checkpoint.status == CheckpointStatus.COMPLETED
    assert peak_mb <= TARGET_PEAK_RSS_MB
