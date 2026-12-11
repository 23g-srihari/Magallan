"""Exhaustive unit, boundary, concurrency, and chaos tests for Step 5.1 embedder."""

import threading
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from magallan.adapters.embeddings import (
    FastEmbedAdapter,
    clear_shared_embedders,
    get_shared_embedder,
)
from magallan.adapters.parsing.tree_sitter_parser import TreeSitterCodeParser
from magallan.adapters.storage import SqliteIndexStore
from magallan.config import load_settings
from magallan.domain.contracts import IndexStatusReason, SymbolChunk, SymbolKind
from magallan.domain.retrieval import (
    format_query_embedding_text,
    format_symbol_embedding_text,
    sanitize_embedding_text,
)
from magallan.errors import ConfigurationError, ModelUnavailableError
from magallan.ports import Embedder

DIGEST_A = "a" * 64
DIGEST_B = "b" * 64
TIME_T1 = datetime(2026, 12, 6, 17, 20, 0, tzinfo=UTC)


class FakeFastEmbedBackend:
    """Deterministic fake backend verifying passage_embed, query_embed, and kwargs."""

    def __init__(self, *, dim: int = 8, fail_mode: str | None = None, delay_s: float = 0.0) -> None:
        self.dim = dim
        self.fail_mode = fail_mode
        self.delay_s = delay_s
        self.passage_batches: list[list[str]] = []
        self.query_calls: list[str] = []

    def passage_embed(
        self, texts: Iterable[str], batch_size: int = 256, **kwargs: Any
    ) -> Iterable[Iterable[float]]:
        del batch_size, kwargs
        batch = list(texts)
        self.passage_batches.append(batch)
        if self.fail_mode == "runtime_error":
            raise RuntimeError("ONNX execution error")
        if self.fail_mode == "short_batch":
            return [[1.0] * self.dim for _ in batch[:-1]]
        bad_lead_values: dict[str, object] = {
            "nan_output": float("nan"),
            "inf_output": float("inf"),
            "bool_output": True,
            "zero_norm": 0.0,
        }
        if self.fail_mode == "wrong_dim":
            return [[1.0] * (self.dim - 1) for _ in batch]
        if self.fail_mode in bad_lead_values:
            lead = bad_lead_values[self.fail_mode]
            return [[lead, *([0.0] * (self.dim - 1))] for _ in batch]  # type: ignore[list-item]
        return [[float(len(text)), 1.0, *([0.0] * (self.dim - 2))] for text in batch]

    def query_embed(self, query: str | Iterable[str], **kwargs: Any) -> Iterable[Iterable[float]]:
        del kwargs
        prompt = query if isinstance(query, str) else next(iter(query))
        self.query_calls.append(prompt)
        if self.fail_mode == "query_error":
            raise RuntimeError("ONNX query failure")
        if self.fail_mode == "empty_query_output":
            return []
        return [[3.0, 4.0, *([0.0] * (self.dim - 2))]]


def _sample_symbol(
    symbol_name: str = "verify_jwt",
    *,
    docstring: str = "Verify JWT signature and expiry.",
    body: str = "def verify_jwt(token: str) -> bool:\n    return bool(token)",
    digest: str = DIGEST_A,
) -> SymbolChunk:
    return SymbolChunk(
        symbol_id=f"src/auth.py::{symbol_name}",
        file_path="src/auth.py",
        language="python",
        kind=SymbolKind.FUNCTION,
        name=symbol_name,
        qualified_name=symbol_name,
        signature=f"def {symbol_name}(token: str) -> bool",
        docstring=docstring,
        body=body,
        start_line=1,
        end_line=2,
        content_hash=digest,
        token_count=12,
    )


def test_text_formatter_sanitizes_control_bytes_surrogates_and_bounds_length() -> None:
    """Strip unsafe chars and surrogates while bounding output cleanly -> valid bounded text."""
    dirty_text = "abc\x00\x07\ud800def\r\nghi\t\x1f"
    cleaned = sanitize_embedding_text(dirty_text)
    assert "\x00" not in cleaned
    assert "\x07" not in cleaned
    assert "\x1f" not in cleaned
    assert "\r" not in cleaned
    assert cleaned.endswith("\nghi\t")
    with pytest.raises(TypeError):
        sanitize_embedding_text(123)  # type: ignore[arg-type]

    huge_body = "def verify_jwt(token: str) -> bool:\n    " + ("x = 1\n    " * 200)
    symbol = _sample_symbol(docstring="Verify signature\x00 cleanly.", body=huge_body)
    formatted = format_symbol_embedding_text(symbol, max_chars=240)
    assert len(formatted) <= 240
    assert "Language: python" in formatted
    assert "Signature: def verify_jwt(token: str) -> bool" in formatted
    assert "Docstring: Verify signature cleanly." in formatted

    tight = format_symbol_embedding_text(symbol, max_chars=70)
    assert len(tight) <= 70
    assert "Language: python" in tight

    assert format_query_embedding_text("  verify\x00 jwt \r\n ", max_chars=80) == "verify jwt"
    assert format_query_embedding_text("abcdefghij" * 20, max_chars=70) == ("abcdefghij" * 7)
    assert format_query_embedding_text("\x00\ud800jwt ", max_chars=80) == "?jwt"
    for blank_query in ("", "   \n\t ", "\x00\x07", "\r\n\x1f "):
        with pytest.raises(ValueError, match="blank"):
            format_query_embedding_text(blank_query)


def test_adapter_protocol_lazy_init_micro_batches_and_asymmetric_embed(tmp_path: Path) -> None:
    """Enforce Protocol compliance, lazy CPU init, batch caps, dedupe, and close -> verified."""
    cache_dir = tmp_path / "cache" / "späce dir"
    local_dir = tmp_path / "local_bge"
    local_dir.mkdir()
    settings = load_settings(
        {
            "embedding_dim": 8,
            "embedding_batch_size": 2,
            "embedding_max_chars": 300,
            "embedding_cache_dir": str(cache_dir),
            "embedding_local_path": str(local_dir),
            "embedding_local_only": True,
            "onnx_threads": 2,
        }
    )
    captured_kwargs: list[dict[str, Any]] = []
    backend = FakeFastEmbedBackend(dim=8)

    def _factory(**kwargs: Any) -> FakeFastEmbedBackend:
        captured_kwargs.append(kwargs)
        return backend

    with FastEmbedAdapter(settings=settings, model_factory=_factory) as adapter:
        assert isinstance(adapter, Embedder)
        assert adapter.model_name == settings.embedding_model
        assert adapter.embedding_dim == 8
        assert adapter.is_loaded() is False
        assert adapter.embed_symbols([]) == ()
        assert adapter.is_loaded() is False

        symbols = [
            _sample_symbol("alpha", digest=DIGEST_A),
            _sample_symbol("beta", digest=DIGEST_A),
            _sample_symbol("gamma", digest=DIGEST_A),
            _sample_symbol("alpha", docstring="Updated doc", digest=DIGEST_B),
        ]
        vectors = adapter.embed_symbols(symbols)
        assert adapter.is_loaded() is True
        assert len(captured_kwargs) == 1
        kwargs_used = captured_kwargs[0]
        assert kwargs_used["providers"] == ["CPUExecutionProvider"]
        assert kwargs_used["threads"] == 2
        assert kwargs_used["enable_cpu_mem_arena"] is False
        assert kwargs_used["local_files_only"] is True
        assert Path(kwargs_used["cache_dir"]) == cache_dir.resolve()
        assert Path(kwargs_used["specific_model_path"]) == local_dir.resolve()

        assert [item_vec.symbol_id for item_vec in vectors] == [
            "src/auth.py::beta",
            "src/auth.py::gamma",
            "src/auth.py::alpha",
        ]
        assert [len(batch) for batch in backend.passage_batches] == [2, 1]
        assert "Docstring: Updated doc" in backend.passage_batches[1][0]
        for item_vec in vectors:
            norm_sq = sum(component * component for component in item_vec.values)
            assert abs(norm_sq - 1.0) < 1e-6

        long_query = "jwt " * 120
        query_vec = adapter.embed_query(long_query)
        assert len(backend.query_calls[0]) <= 300
        assert len(query_vec) == 8
        assert abs(query_vec[0] - 0.6) < 1e-6
        assert abs(query_vec[1] - 0.8) < 1e-6
    assert adapter.is_loaded() is False
    reloaded = adapter.embed_query("reload after close")
    assert adapter.is_loaded() is True
    assert len(reloaded) == 8
    assert len(captured_kwargs) == 2
    adapter.close()


@pytest.mark.parametrize(
    ("fail_mode", "expected_code"),
    [
        ("runtime_error", "symbol_embedding_failed"),
        ("short_batch", "embedding_batch_mismatch"),
        ("wrong_dim", "invalid_embedding_output"),
        ("nan_output", "invalid_embedding_output"),
        ("inf_output", "invalid_embedding_output"),
        ("bool_output", "invalid_embedding_output"),
        ("zero_norm", "invalid_embedding_output"),
    ],
)
def test_adapter_rejects_bad_model_outputs_cleanly(fail_mode: str, expected_code: str) -> None:
    """Turn ONNX batch failures, wrong dims, NaN/Inf/bool, and zero norms into ModelUnavailableError."""  # noqa: E501
    settings = load_settings({"embedding_dim": 8})
    adapter = FastEmbedAdapter(
        settings=settings,
        model_factory=lambda **_: FakeFastEmbedBackend(dim=8, fail_mode=fail_mode),
    )
    with pytest.raises(ModelUnavailableError) as exc_info:
        adapter.embed_symbols([_sample_symbol("alpha")])
    assert exc_info.value.code == expected_code


def test_adapter_handles_offline_corrupt_and_missing_local_dir_errors(tmp_path: Path) -> None:
    """Raise actionable ModelUnavailableError for missing local dir, load failure, bad query."""
    missing_dir = tmp_path / "missing_onnx"
    bad_local_settings = load_settings(
        {"embedding_dim": 8, "embedding_local_path": str(missing_dir)}
    )
    missing_adapter = FastEmbedAdapter(settings=bad_local_settings)
    with pytest.raises(ModelUnavailableError) as missing_exc:
        missing_adapter.embed_query("check missing dir")
    assert missing_exc.value.code == "missing_local_model_dir"

    def _corrupt_factory(**kwargs: Any) -> FakeFastEmbedBackend:
        del kwargs
        raise OSError("InvalidProtobuf: truncated ONNX file")

    corrupt_adapter = FastEmbedAdapter(
        settings=load_settings({"embedding_dim": 8, "embedding_local_only": True}),
        model_factory=_corrupt_factory,
    )
    with pytest.raises(ModelUnavailableError) as corrupt_exc:
        corrupt_adapter.embed_symbols([_sample_symbol("alpha")])
    assert corrupt_exc.value.code == "embedding_model_load_failed"
    assert corrupt_exc.value.context["local_files_only"] is True

    query_err_adapter = FastEmbedAdapter(
        settings=load_settings({"embedding_dim": 8}),
        model_factory=lambda **_: FakeFastEmbedBackend(dim=8, fail_mode="query_error"),
    )
    with pytest.raises(ModelUnavailableError) as query_exc:
        query_err_adapter.embed_query("trigger query failure")
    assert query_exc.value.code == "query_embedding_failed"

    empty_q_adapter = FastEmbedAdapter(
        settings=load_settings({"embedding_dim": 8}),
        model_factory=lambda **_: FakeFastEmbedBackend(dim=8, fail_mode="empty_query_output"),
    )
    with pytest.raises(ModelUnavailableError) as empty_q_exc:
        empty_q_adapter.embed_query("trigger empty output")
    assert empty_q_exc.value.code == "embedding_batch_mismatch"

    with pytest.raises(ConfigurationError):
        load_settings({"embedding_cache_dir": "   "})
    with pytest.raises(ConfigurationError):
        load_settings({"embedding_local_path": "bad\x00path"})


def test_concurrent_singleton_loads_once_and_same_dim_model_switch_detected(
    tmp_path: Path,
) -> None:
    """Serialize parallel model init to 1 session and detect same-dim model swaps cleanly."""
    init_count = 0
    count_lock = threading.Lock()
    backend = FakeFastEmbedBackend(dim=8)

    def _slow_factory(**kwargs: Any) -> FakeFastEmbedBackend:
        del kwargs
        nonlocal init_count
        time.sleep(0.03)
        with count_lock:
            init_count += 1
        return backend

    adapter = FastEmbedAdapter(
        settings=load_settings({"embedding_dim": 8}),
        model_factory=_slow_factory,
    )
    outputs: list[tuple[float, ...]] = []
    barrier = threading.Barrier(4)

    def _worker(query_text: str) -> None:
        barrier.wait()
        outputs.append(adapter.embed_query(query_text))

    threads = [threading.Thread(target=_worker, args=(f"q{idx}",)) for idx in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert init_count == 1
    assert len(outputs) == 4

    clear_shared_embedders()
    s1 = get_shared_embedder(load_settings({"embedding_dim": 384}))
    s2 = get_shared_embedder(load_settings({"embedding_dim": 384}))
    assert s1 is s2
    clear_shared_embedders()

    bge_settings = load_settings(
        {"embedding_dim": 384, "embedding_model": "BAAI/bge-small-en-v1.5"}
    )
    arctic_settings = load_settings(
        {"embedding_dim": 384, "embedding_model": "snowflake/snowflake-arctic-embed-s"}
    )
    parsed = TreeSitterCodeParser().parse_file("src/a.py", b"def ping(): return 1\n", TIME_T1)
    with SqliteIndexStore(tmp_path, settings=bge_settings, clock=lambda: TIME_T1) as store:
        store.upsert_parsed_file(parsed)
    with SqliteIndexStore(tmp_path, settings=arctic_settings, clock=lambda: TIME_T1) as swapped:
        health = swapped.health()
        assert health.status_reason == IndexStatusReason.SCHEMA_MISMATCH
        rebuilt = swapped.bootstrap()
        assert rebuilt.status_reason == IndexStatusReason.REBUILT_SCHEMA_MISMATCH
