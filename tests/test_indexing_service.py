"""End-to-end and edge-case tests for Step 7.2 IndexingService, GPU probe, and SSD guard."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from magallan.adapters.embeddings import FastEmbedAdapter, probe_gpu_execution_provider
from magallan.adapters.storage import SqliteEmbeddingQueue, SqliteIndexStore
from magallan.app import IndexingDependencies, IndexingService
from magallan.config import ConfigurationError, ModelUnavailableError, ParsingError, load_settings
from magallan.domain.indexing import (
    PHASE1_SSD_BUFFER_BYTES,
    PHASE2_SSD_BUFFER_BYTES,
    CheckpointStatus,
    IndexingMode,
    IndexingProgress,
    check_ssd_free_space,
    compute_cpu_onnx_threads,
    estimate_indexing_plan,
    format_indexing_choice_prompt,
)

NOW = datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC)


class _DeterministicBackend:
    def __init__(self, captured_texts: list[str] | None = None, *, fail: bool = False) -> None:
        self.captured_texts = captured_texts if captured_texts is not None else []
        self._fail = fail

    def passage_embed(self, texts: Any, **_kwargs: Any) -> list[list[float]]:
        if self._fail:
            raise RuntimeError("offline model failure")
        batch = list(texts)
        self.captured_texts.extend(batch)
        return [[1.0 if idx == 0 else 0.0 for idx in range(384)] for _ in batch]

    def query_embed(self, query: Any, **_kwargs: Any) -> list[list[float]]:
        if self._fail:
            raise RuntimeError("CUDA probe crash")
        _ = query
        return [[1.0 if idx == 0 else 0.0 for idx in range(384)]]


def test_ssd_guard_cpu_threads_and_hardware_aware_prompt() -> None:
    """Enforce Phase 1/2 SSD guards, CPU thread bounds, and accuracy prompt details."""
    assert compute_cpu_onnx_threads(None) == 2
    assert compute_cpu_onnx_threads(8) == 4
    assert compute_cpu_onnx_threads(16) == 4

    ok = check_ssd_free_space(200_000_000, 10_000_000, buffer_bytes=PHASE1_SSD_BUFFER_BYTES)
    assert ok.allowed is True
    low = check_ssd_free_space(100_000_000, 10_000_000, buffer_bytes=PHASE2_SSD_BUFFER_BYTES)
    assert low.allowed is False
    assert "Insufficient free SSD space" in low.reason

    gpu_est = estimate_indexing_plan(1000, cpu_cores=8, has_gpu=True)
    prompt = format_indexing_choice_prompt(gpu_est)
    assert "8 cores, GPU detected" in prompt
    assert "Recall@5" in prompt


def test_gpu_probe_success_and_silent_cpu_fallback() -> None:
    """Use GPU batch=32 when 1-word probe succeeds and fall back to CPU on probe failure."""
    settings = load_settings()
    no_gpu = probe_gpu_execution_provider(settings, available_providers=())
    assert no_gpu.is_gpu is False
    assert no_gpu.provider == "CPUExecutionProvider"
    assert no_gpu.batch_size == settings.embedding_batch_size

    gpu_ok = probe_gpu_execution_provider(
        settings,
        available_providers=("CUDAExecutionProvider", "CPUExecutionProvider"),
        model_factory=lambda **_kw: _DeterministicBackend(),
    )
    assert gpu_ok.is_gpu is True
    assert gpu_ok.provider == "CUDAExecutionProvider"
    assert gpu_ok.batch_size == 32

    gpu_fail = probe_gpu_execution_provider(
        settings,
        available_providers=("DmlExecutionProvider",),
        model_factory=lambda **_kw: _DeterministicBackend(fail=True),
    )
    assert gpu_fail.is_gpu is False
    assert gpu_fail.provider == "CPUExecutionProvider"
    assert "GPU probe failed" in gpu_fail.fallback_reason


def test_indexing_service_instant_mode_incremental_delete_and_corrupt_isolation(
    tmp_path: Path,
) -> None:
    """Verify Instant Mode incremental skips, deletion pruning, and corrupt-file isolation."""
    settings = load_settings()
    with IndexingService(
        tmp_path,
        settings=settings,
        deps=IndexingDependencies(free_bytes_fn=lambda: 5_000_000_000),
        clock=lambda: NOW,
    ) as svc_empty:
        with pytest.raises(ConfigurationError, match="Cloud indexing mode"):
            svc_empty.index(IndexingMode.CLOUD)

        empty_res = svc_empty.index(IndexingMode.INSTANT)
        assert empty_res.checkpoint.status == CheckpointStatus.COMPLETED
        assert empty_res.parsed_files == 0

        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "alpha.py").write_text(
            "def greet() -> int:\n    return 1\n", encoding="utf-8"
        )
        (tmp_path / "src" / "beta.py").write_text(
            "def helper() -> int:\n    return 2\n", encoding="utf-8"
        )

        first = svc_empty.index(IndexingMode.INSTANT)
        assert first.parsed_files == 2
        assert first.skipped_unchanged_files == 0

        second = svc_empty.index(IndexingMode.INSTANT)
        assert second.parsed_files == 0
        assert second.skipped_unchanged_files == 2

        (tmp_path / "src" / "beta.py").unlink()
        third = svc_empty.index(IndexingMode.INSTANT)
        assert third.deleted_files == 1

        real_parser = svc_empty._parser

    class _FaultyParser:
        def supported_languages(self) -> frozenset[str]:
            return real_parser.supported_languages()

        def parse_file(self, file_path: str, source_bytes: bytes, indexed_at: datetime) -> Any:
            if file_path.endswith("broken.py"):
                raise ParsingError("corrupt syntax", code="bad_file")
            return real_parser.parse_file(file_path, source_bytes, indexed_at)

    (tmp_path / "src" / "broken.py").write_text("def oops():\n", encoding="utf-8")
    (tmp_path / "src" / "gamma.py").write_text(
        "def fine() -> int:\n    return 3\n", encoding="utf-8"
    )
    with IndexingService(
        tmp_path,
        settings=settings,
        deps=IndexingDependencies(
            parser=_FaultyParser(),
            free_bytes_fn=lambda: 5_000_000_000,
        ),
        clock=lambda: NOW,
    ) as svc_faulty:
        faulty_res = svc_faulty.index(IndexingMode.INSTANT)
        assert faulty_res.failed_files == 1
        assert faulty_res.parsed_files == 1


def test_indexing_service_short_card_ai_calls_hints_shutdown_and_low_ssd(tmp_path: Path) -> None:
    """Embed 100% symbols with Calls hints, emit progress, shut down ONNX, and guard SSD."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "billing.py").write_text(
        "def charge() -> int:\n    return validate_card()\n\n"
        "def validate_card() -> int:\n    return 1\n",
        encoding="utf-8",
    )
    settings = load_settings({"embedding_batch_size": 1})
    captured_cards: list[str] = []
    created_adapters: list[FastEmbedAdapter] = []
    events: list[IndexingProgress] = []

    def _factory(cfg: Any, _probe: Any) -> FastEmbedAdapter:
        adapter = FastEmbedAdapter(
            settings=cfg,
            model_factory=lambda **_kw: _DeterministicBackend(captured_cards),
        )
        created_adapters.append(adapter)
        return adapter

    with IndexingService(
        tmp_path,
        settings=settings,
        deps=IndexingDependencies(
            embedder_factory=_factory,
            free_bytes_fn=lambda: 5_000_000_000,
        ),
        clock=lambda: NOW,
    ) as svc:
        res = svc.index(IndexingMode.SHORT_CARD_AI, on_progress=events.append)
    assert res.checkpoint.status == CheckpointStatus.COMPLETED
    assert res.embedded_symbols == 2
    assert any("Calls: validate_card" in card for card in captured_cards)
    assert any(ev.phase == 2 for ev in events)
    assert created_adapters
    assert created_adapters[0].is_loaded() is False
    assert SqliteEmbeddingQueue(tmp_path, settings=settings).count_unembedded_symbols() == 0

    (tmp_path / "src" / "extra.py").write_text(
        "def extra_fn() -> int:\n    return 9\n", encoding="utf-8"
    )
    with IndexingService(
        tmp_path,
        settings=settings,
        deps=IndexingDependencies(
            embedder_factory=_factory,
            free_bytes_fn=lambda: 200_000_000,
        ),
        clock=lambda: NOW,
    ) as low_disk_svc:
        low_res = low_disk_svc.index(IndexingMode.SHORT_CARD_AI)
    assert low_res.checkpoint.status == CheckpointStatus.FAILED
    assert "Insufficient free SSD space" in low_res.checkpoint.note
    with SqliteIndexStore(tmp_path, settings=settings) as store:
        assert "src/extra.py" in store.list_indexed_files()


def test_indexing_service_pause_mid_phase2_edit_while_paused_and_offline_failure(
    tmp_path: Path,
) -> None:
    """Pause after batch 1, edit a file while paused, resume to 100%, and handle offline fail."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a_mod.py").write_text(
        "def fn_a() -> int:\n    return 1\n", encoding="utf-8"
    )
    (tmp_path / "src" / "b_mod.py").write_text(
        "def fn_b() -> int:\n    return 2\n", encoding="utf-8"
    )
    settings = load_settings({"embedding_batch_size": 1})
    batch_counter = {"count": 0}

    def _factory(cfg: Any, _probe: Any) -> FastEmbedAdapter:
        return FastEmbedAdapter(
            settings=cfg,
            model_factory=lambda **_kw: _DeterministicBackend(),
        )

    def _pause_after_one(progress: IndexingProgress) -> None:
        if progress.phase == 2:
            batch_counter["count"] += 1

    with IndexingService(
        tmp_path,
        settings=settings,
        deps=IndexingDependencies(
            embedder_factory=_factory,
            free_bytes_fn=lambda: 5_000_000_000,
        ),
        clock=lambda: NOW,
    ) as svc:
        paused_res = svc.index(
            IndexingMode.SHORT_CARD_AI,
            pause_requested=lambda: batch_counter["count"] >= 1,
            on_progress=_pause_after_one,
        )
        assert paused_res.paused is True
        assert paused_res.checkpoint.status == CheckpointStatus.PAUSED
        assert paused_res.embedded_symbols == 1

        (tmp_path / "src" / "a_mod.py").write_text(
            "def fn_a_new() -> int:\n    return 42\n", encoding="utf-8"
        )
        resumed_res = svc.resume()
    assert resumed_res.paused is False
    assert resumed_res.checkpoint.status == CheckpointStatus.COMPLETED
    assert SqliteEmbeddingQueue(tmp_path, settings=settings).count_unembedded_symbols() == 0

    (tmp_path / "src" / "c_mod.py").write_text(
        "def fn_c() -> int:\n    return 3\n", encoding="utf-8"
    )

    def _offline_factory(cfg: Any, _probe: Any) -> FastEmbedAdapter:
        return FastEmbedAdapter(
            settings=cfg,
            model_factory=lambda **_kw: _DeterministicBackend(fail=True),
        )

    with IndexingService(
        tmp_path,
        settings=settings,
        deps=IndexingDependencies(
            embedder_factory=_offline_factory,
            free_bytes_fn=lambda: 5_000_000_000,
        ),
        clock=lambda: NOW,
    ) as offline_svc:
        offline_res = offline_svc.index(IndexingMode.SHORT_CARD_AI)
    assert offline_res.checkpoint.status == CheckpointStatus.FAILED
    assert offline_res.checkpoint.can_resume() is True
    _ = ModelUnavailableError
