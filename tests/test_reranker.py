"""Exhaustive unit, boundary, concurrency, and chaos tests for Step 5.2 reranker."""

import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
from flashrank import RerankRequest

from magallan.adapters.rerank import (
    FlashRankAdapter,
    clear_shared_rerankers,
    get_shared_reranker,
)
from magallan.config import load_settings
from magallan.domain.contracts import RerankCandidate, RerankResult
from magallan.domain.retrieval import (
    build_ranked_results,
    prepare_rerank_candidates,
    validate_rerank_query,
)
from magallan.errors import ConfigurationError, ModelUnavailableError
from magallan.ports import Reranker


def _fail_runtime(_: list[dict[str, Any]]) -> Any:
    raise RuntimeError("ONNX cross-encoder inference failed")


FAILURE_RESPONSES: dict[str, Callable[[list[dict[str, Any]]], Any]] = {
    "runtime_error": _fail_runtime,
    "non_list": lambda _: {"unexpected": True},
    "malformed_entry": lambda _: ["bad-entry"],
    "nan_score": lambda passages: [{"id": passages[0]["id"], "score": float("nan")}],
    "bool_score": lambda passages: [{"id": passages[0]["id"], "score": True}],
    "unknown_id": lambda _: [{"id": "ghost::symbol", "score": 0.9}],
    "missing_id": lambda passages: [{"id": entry["id"], "score": 0.5} for entry in passages[1:]],
}


class FakeRankerBackend:
    """Deterministic fake FlashRank backend testing scoring, mutation, and failures."""

    def __init__(self, *, fail_mode: str | None = None) -> None:
        self.fail_mode = fail_mode
        self.requests: list[tuple[str | None, list[dict[str, Any]]]] = []

    def rerank(self, request: RerankRequest) -> list[dict[str, Any]]:
        self.requests.append((request.query, [dict(entry) for entry in request.passages]))
        if self.fail_mode is not None:
            handler = FAILURE_RESPONSES[self.fail_mode]
            return handler(request.passages)  # type: ignore[no-any-return]
        for idx, passage in enumerate(request.passages):
            lower_text = str(passage["text"]).lower()
            query_words = [token for token in str(request.query).lower().split() if token]
            overlap = sum(1 for token in query_words if token in lower_text)
            passage["score"] = np.float32(0.1 * overlap + 0.01 * idx)
        request.passages.sort(key=lambda entry: float(entry["score"]), reverse=True)
        return cast(list[dict[str, Any]], request.passages)


def _candidate(candidate_id: str, text: str) -> RerankCandidate:
    return RerankCandidate(candidate_id=candidate_id, text=text)


def test_contracts_query_sanitization_and_candidate_prep_edge_cases() -> None:
    """Enforce contract immutability, NUL/surrogate stripping, dedupe, and tie-breaks -> pass."""
    with pytest.raises(ValueError, match="blank"):
        RerankCandidate(candidate_id="   ", text="valid")
    with pytest.raises(ValueError, match="blank"):
        RerankCandidate(candidate_id="c1", text="   \n ")
    with pytest.raises(ValueError, match="finite"):
        RerankResult(candidate_id="c1", rerank_score=float("nan"), rank=1)
    with pytest.raises(ValueError, match="finite"):
        RerankResult(candidate_id="c1", rerank_score=True, rank=1)

    dirty_query = "  verify\x00\x07\ud800 token \r\n flow\t "
    cleaned_query = validate_rerank_query(dirty_query, max_chars=80)
    assert cleaned_query == "verify? token \n flow"
    for blank_query in ("", "  \t\n ", "\x00\x07"):
        with pytest.raises(ValueError, match="blank"):
            validate_rerank_query(blank_query)

    candidates = [
        _candidate("sym::1", "first\x00 occurrence body"),
        _candidate("sym::2", "second candidate " * 20),
        _candidate("sym::1", "duplicate lower priority should be ignored"),
        _candidate("sym::3", "third candidate"),
    ]
    prepared = prepare_rerank_candidates(candidates, max_candidates=2, max_chars=70)
    assert [entry.candidate_id for entry in prepared] == ["sym::1", "sym::2"]
    assert "\x00" not in prepared[0].text
    assert prepared[0].text == "first occurrence body"
    assert len(prepared[1].text) <= 70

    tied = build_ranked_results(
        ["sym::alpha", "sym::beta", "sym::gamma"],
        [
            ("sym::gamma", np.float32(0.5)),
            ("sym::alpha", np.float32(0.5)),
            ("sym::beta", np.float32(0.9)),
        ],
    )
    assert [(entry.candidate_id, entry.rank) for entry in tied] == [
        ("sym::beta", 1),
        ("sym::alpha", 2),
        ("sym::gamma", 3),
    ]


def test_adapter_protocol_lazy_init_safe_cache_top_k_cap_and_close(tmp_path: Path) -> None:
    """Verify Reranker Protocol, OS-safe cache dir, top_k capping, np.float32, and close."""
    custom_cache = tmp_path / "flashrank cache" / "späce dir"
    settings = load_settings(
        {
            "rerank_top_k": 2,
            "rerank_max_tokens": 128,
            "rerank_max_chars": 120,
            "reranker_cache_dir": str(custom_cache),
            "reranker_local_only": True,
            "onnx_threads": 1,
        }
    )
    captured_kwargs: list[dict[str, Any]] = []
    backend = FakeRankerBackend()

    def _factory(**kwargs: Any) -> FakeRankerBackend:
        captured_kwargs.append(kwargs)
        return backend

    adapter = FlashRankAdapter(settings=settings, model_factory=_factory)
    assert isinstance(adapter, Reranker)
    assert adapter.model_name == settings.reranker_model
    assert adapter.max_tokens == 128
    assert adapter.is_loaded() is False
    assert adapter.rerank("verify jwt token", []) == ()
    assert adapter.is_loaded() is False

    candidates = [
        _candidate("sym::low", "unrelated database migration helper"),
        _candidate("sym::high", "verify jwt bearer token expiration"),
        _candidate("sym::skipped", "extra third candidate beyond top_k=2"),
    ]
    results = adapter.rerank("verify jwt token", candidates)
    assert adapter.is_loaded() is True
    assert len(captured_kwargs) == 1
    assert Path(captured_kwargs[0]["cache_dir"]) == custom_cache.resolve()
    assert captured_kwargs[0]["max_length"] == 128
    assert captured_kwargs[0]["local_files_only"] is True
    assert captured_kwargs[0]["onnx_threads"] == 1

    sent_passages = backend.requests[0][1]
    assert [entry["id"] for entry in sent_passages] == ["sym::low", "sym::high"]
    assert results[0].candidate_id == "sym::high"
    assert results[0].rank == 1
    assert isinstance(results[0].rerank_score, float)
    assert results[1].candidate_id == "sym::low"
    assert results[1].rank == 2

    def _capture_default(**kwargs: Any) -> FakeRankerBackend:
        captured_kwargs.append(kwargs)
        return backend

    default_adapter = FlashRankAdapter(model_factory=_capture_default)
    assert default_adapter.max_tokens == 192
    long_cands = [_candidate(f"c::{i}", f"candidate body {i} " + ("x" * 700)) for i in range(18)]
    default_adapter.rerank("candidate body", long_cands)
    assert len(backend.requests[-1][1]) == 15
    assert all(len(entry["text"]) <= 600 for entry in backend.requests[-1][1])
    default_cache = Path(captured_kwargs[-1]["cache_dir"])
    assert default_cache != Path("/tmp")
    assert Path(tempfile.gettempdir()).resolve() in default_cache.parents

    adapter.close()
    assert adapter.is_loaded() is False


@pytest.mark.parametrize(
    ("fail_mode", "expected_code"),
    [
        ("runtime_error", "rerank_inference_failed"),
        ("non_list", "invalid_rerank_output"),
        ("malformed_entry", "invalid_rerank_output"),
        ("nan_score", "invalid_rerank_output"),
        ("bool_score", "invalid_rerank_output"),
        ("unknown_id", "invalid_rerank_output"),
        ("missing_id", "invalid_rerank_output"),
    ],
)
def test_adapter_maps_malformed_outputs_and_runtime_errors(
    fail_mode: str, expected_code: str
) -> None:
    """Convert bad backend outputs, NaN/bool scores, and missing IDs to ModelUnavailableError."""
    adapter = FlashRankAdapter(
        model_factory=lambda **_: FakeRankerBackend(fail_mode=fail_mode),
    )
    candidates = [_candidate("c1", "first passage"), _candidate("c2", "second passage")]
    with pytest.raises(ModelUnavailableError) as exc_info:
        adapter.rerank("find passage", candidates)
    assert exc_info.value.code == expected_code


def test_offline_missing_partial_corrupt_and_invalid_settings_errors(tmp_path: Path) -> None:
    """Reject offline missing/partial weights, bad model names, bad top_k, and invalid config."""
    offline_cache = tmp_path / "offline_cache"
    offline_settings = load_settings(
        {"reranker_cache_dir": str(offline_cache), "reranker_local_only": True}
    )
    offline_adapter = FlashRankAdapter(settings=offline_settings)
    with pytest.raises(ModelUnavailableError) as missing_exc:
        offline_adapter.rerank("jwt check", [_candidate("c1", "def jwt_check(): pass")])
    assert missing_exc.value.code == "missing_local_reranker_files"

    partial_dir = offline_cache / offline_settings.reranker_model
    partial_dir.mkdir(parents=True)
    (partial_dir / "config.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ModelUnavailableError) as partial_exc:
        offline_adapter.rerank("jwt check", [_candidate("c1", "def jwt_check(): pass")])
    assert partial_exc.value.code == "missing_local_reranker_files"
    assert "tokenizer.json" in str(partial_exc.value.context["missing_files"])

    unsupported_adapter = FlashRankAdapter(
        settings=load_settings(
            {"reranker_model": "nonexistent-tiny-model", "reranker_cache_dir": str(offline_cache)}
        )
    )
    with pytest.raises(ModelUnavailableError) as unsupported_exc:
        unsupported_adapter.rerank("jwt check", [_candidate("c1", "def jwt_check(): pass")])
    assert unsupported_exc.value.code == "unsupported_reranker_model"

    corrupt_adapter = FlashRankAdapter(
        model_factory=lambda **_: (_ for _ in ()).throw(OSError("corrupt zip header"))
    )
    with pytest.raises(ModelUnavailableError) as corrupt_exc:
        corrupt_adapter.rerank("jwt check", [_candidate("c1", "def jwt_check(): pass")])
    assert corrupt_exc.value.code == "reranker_model_load_failed"

    with pytest.raises(ValueError, match="top_k"):
        corrupt_adapter.rerank("jwt check", [_candidate("c1", "valid")], top_k=0)
    with pytest.raises(ValueError, match="top_k"):
        corrupt_adapter.rerank("jwt check", [_candidate("c1", "valid")], top_k=True)
    with pytest.raises(ConfigurationError):
        load_settings({"reranker_cache_dir": "   "})
    with pytest.raises(ConfigurationError):
        load_settings({"reranker_cache_dir": "bad\x00dir"})
    with pytest.raises(ConfigurationError):
        load_settings({"rerank_max_chars": 16})


def test_concurrent_singleton_init_shared_registry_and_context_manager() -> None:
    """Serialize parallel initialization and isolate singletons by top_k/max_chars/tokens."""
    init_count = 0
    count_lock = threading.Lock()
    backend = FakeRankerBackend()

    def _slow_factory(**kwargs: Any) -> FakeRankerBackend:
        del kwargs
        nonlocal init_count
        time.sleep(0.03)
        with count_lock:
            init_count += 1
        return backend

    barrier = threading.Barrier(4)
    results_by_thread: list[tuple[RerankResult, ...]] = []
    with FlashRankAdapter(model_factory=_slow_factory) as adapter:

        def _worker(query_text: str) -> None:
            barrier.wait()
            results_by_thread.append(
                adapter.rerank(query_text, [_candidate("c1", "verify bearer token")])
            )

        threads = [threading.Thread(target=_worker, args=(f"verify {idx}",)) for idx in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert adapter.is_loaded() is True

    assert adapter.is_loaded() is False
    assert init_count == 1
    assert len(results_by_thread) == 4

    clear_shared_rerankers()
    first = get_shared_reranker(load_settings({"rerank_max_tokens": 192, "rerank_top_k": 15}))
    second = get_shared_reranker(load_settings({"rerank_max_tokens": 192, "rerank_top_k": 15}))
    diff_tokens = get_shared_reranker(load_settings({"rerank_max_tokens": 128, "rerank_top_k": 15}))
    diff_top_k = get_shared_reranker(load_settings({"rerank_max_tokens": 192, "rerank_top_k": 10}))
    diff_chars = get_shared_reranker(load_settings({"rerank_max_chars": 300, "rerank_top_k": 15}))
    assert first is second
    assert first is not diff_tokens
    assert first is not diff_top_k
    assert first is not diff_chars
    clear_shared_rerankers()
