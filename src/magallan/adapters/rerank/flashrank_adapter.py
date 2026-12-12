"""Memory-capped FlashRank ONNX cross-encoder adapter behind the Reranker Protocol."""

import gc
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol, cast

import onnxruntime as ort
from flashrank import Ranker, RerankRequest
from flashrank.Config import listwise_rankers, model_file_map

from magallan.config import MAX_RERANK_TOP_K, MagallanSettings, load_settings
from magallan.domain.contracts import RerankCandidate, RerankResult
from magallan.domain.retrieval import (
    build_ranked_results,
    prepare_rerank_candidates,
    validate_rerank_query,
)
from magallan.errors import ModelUnavailableError

CPU_PROVIDER = "CPUExecutionProvider"
DEFAULT_FLASHRANK_CACHE_SUBDIR = "magallan_flashrank"
REQUIRED_ONNX_TOKENIZER_FILES = (
    "config.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "tokenizer.json",
)


class RankerBackend(Protocol):
    """Minimal runtime duck-type interface required from FlashRank Ranker."""

    def rerank(self, request: RerankRequest) -> list[dict[str, Any]]: ...


RerankerFactory = Callable[..., RankerBackend]


def _resolve_reranker_cache_dir(raw_cache_dir: str | None) -> Path:
    if raw_cache_dir is None:
        return (Path(tempfile.gettempdir()) / DEFAULT_FLASHRANK_CACHE_SUBDIR).resolve(strict=False)
    return Path(raw_cache_dir).expanduser().resolve(strict=False)


def _required_files_for_model(model_name: str) -> tuple[str, ...]:
    model_file = model_file_map.get(model_name)
    if model_file is None:
        raise ModelUnavailableError(
            f"Unsupported FlashRank reranker model: {model_name!r}.",
            code="unsupported_reranker_model",
            context={"model_name": model_name},
            retryable=False,
        )
    if model_name in listwise_rankers:
        return (model_file,)
    return (model_file, *REQUIRED_ONNX_TOKENIZER_FILES)


def _find_missing_model_files(cache_dir: Path, model_name: str) -> list[str]:
    model_dir = cache_dir / model_name
    required_files = _required_files_for_model(model_name)
    return [
        filename
        for filename in required_files
        if not (model_dir / filename).is_file() or (model_dir / filename).stat().st_size == 0
    ]


def _apply_cpu_session_caps(ranker: Ranker, model_name: str, onnx_threads: int) -> None:
    if model_name in listwise_rankers or getattr(ranker, "llm_model", None) is not None:
        return
    model_file = model_file_map[model_name]
    session_options = ort.SessionOptions()
    session_options.intra_op_num_threads = onnx_threads
    session_options.enable_cpu_mem_arena = False
    ranker.session = ort.InferenceSession(
        str(ranker.model_dir / model_file),
        sess_options=session_options,
        providers=[CPU_PROVIDER],
    )


def _default_reranker_factory(
    *,
    model_name: str,
    cache_dir: str,
    max_length: int,
    local_files_only: bool,
    onnx_threads: int,
) -> RankerBackend:
    cache_path = Path(cache_dir)
    missing_files = _find_missing_model_files(cache_path, model_name)
    if local_files_only and missing_files:
        raise ModelUnavailableError(
            f"Local FlashRank model files missing for {model_name!r} in {cache_path / model_name}.",
            code="missing_local_reranker_files",
            context={"model_name": model_name, "missing_files": missing_files},
            retryable=False,
        )
    ranker = Ranker(
        model_name=model_name,
        cache_dir=cache_dir,
        max_length=max_length,
        log_level="ERROR",
    )
    _apply_cpu_session_caps(ranker, model_name, onnx_threads)
    return cast(RankerBackend, ranker)


def _resolve_top_k(requested_top_k: int | None, configured_top_k: int) -> int:
    if requested_top_k is None:
        return configured_top_k
    if isinstance(requested_top_k, bool) or not isinstance(requested_top_k, int):
        raise ValueError("top_k must be an integer.")
    if requested_top_k < 1 or requested_top_k > MAX_RERANK_TOP_K:
        raise ValueError(f"top_k must be between 1 and {MAX_RERANK_TOP_K}.")
    return requested_top_k


def _extract_scored_pairs(
    raw_ranked: Sequence[Mapping[str, Any]],
    model_name: str,
) -> list[tuple[object, object]]:
    if not isinstance(raw_ranked, list):
        raise ModelUnavailableError(
            f"Reranker {model_name!r} returned non-list output.",
            code="invalid_rerank_output",
            context={"model_name": model_name},
            retryable=False,
        )
    scored_pairs: list[tuple[object, object]] = []
    for raw_entry in raw_ranked:
        if not isinstance(raw_entry, Mapping):
            raise ModelUnavailableError(
                f"Reranker {model_name!r} returned malformed entry.",
                code="invalid_rerank_output",
                context={"model_name": model_name},
                retryable=False,
            )
        scored_pairs.append((raw_entry.get("id"), raw_entry.get("score")))
    return scored_pairs


class FlashRankAdapter:
    """Lazy thread-safe FlashRank cross-encoder adapter with OS-safe caching and caps."""

    def __init__(
        self,
        settings: MagallanSettings | None = None,
        model_factory: RerankerFactory | None = None,
    ) -> None:
        self._settings = settings or load_settings()
        self._model_factory = model_factory or _default_reranker_factory
        self._model_lock = threading.RLock()
        self._ranker: RankerBackend | None = None

    @property
    def model_name(self) -> str:
        """Return configured FlashRank cross-encoder model identifier."""
        return self._settings.reranker_model

    @property
    def max_tokens(self) -> int:
        """Return configured cross-encoder max token sequence length."""
        return self._settings.rerank_max_tokens

    def __enter__(self) -> "FlashRankAdapter":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def is_loaded(self) -> bool:
        """Return True if the FlashRank ONNX session is initialized in RAM."""
        with self._model_lock:
            return self._ranker is not None

    def close(self) -> None:
        """Release the loaded FlashRank session and run garbage collection."""
        with self._model_lock:
            if self._ranker is not None:
                self._ranker = None
                gc.collect()

    def rerank(
        self,
        query: str,
        candidates: Sequence[RerankCandidate],
        top_k: int | None = None,
    ) -> tuple[RerankResult, ...]:
        """Validate query and candidates, cap to top_k, and return sorted RerankResults."""
        clean_query = validate_rerank_query(query, max_chars=self._settings.rerank_max_chars)
        effective_top_k = _resolve_top_k(top_k, self._settings.rerank_top_k)
        if not candidates:
            return ()
        prepared = prepare_rerank_candidates(
            candidates,
            max_candidates=effective_top_k,
            max_chars=self._settings.rerank_max_chars,
        )
        request = RerankRequest(
            query=clean_query,
            passages=[
                {"id": candidate.candidate_id, "text": candidate.text} for candidate in prepared
            ],
        )
        raw_ranked = self._run_rerank_request(request)
        scored_pairs = _extract_scored_pairs(raw_ranked, self.model_name)
        expected_ids = [candidate.candidate_id for candidate in prepared]
        try:
            return build_ranked_results(expected_ids, scored_pairs)
        except ValueError as exc:
            raise ModelUnavailableError(
                f"Reranker {self.model_name!r} returned invalid output: {exc}",
                code="invalid_rerank_output",
                context={"model_name": self.model_name, "candidate_count": len(prepared)},
                retryable=False,
            ) from exc

    def _run_rerank_request(self, request: RerankRequest) -> list[dict[str, Any]]:
        with self._model_lock:
            ranker = self._ensure_ranker_loaded()
            try:
                return ranker.rerank(request)
            except ModelUnavailableError:
                raise
            except Exception as exc:
                raise ModelUnavailableError(
                    f"Reranking failed for model {self.model_name!r}: {exc}",
                    code="rerank_inference_failed",
                    context={"model_name": self.model_name},
                    retryable=True,
                ) from exc

    def _build_factory_kwargs(self) -> dict[str, Any]:
        resolved_cache = _resolve_reranker_cache_dir(self._settings.reranker_cache_dir)
        return {
            "model_name": self.model_name,
            "cache_dir": str(resolved_cache),
            "max_length": self.max_tokens,
            "local_files_only": self._settings.reranker_local_only,
            "onnx_threads": self._settings.onnx_threads,
        }

    def _ensure_ranker_loaded(self) -> RankerBackend:
        if self._ranker is not None:
            return self._ranker
        factory_kwargs = self._build_factory_kwargs()
        try:
            loaded_ranker = self._model_factory(**factory_kwargs)
        except ModelUnavailableError:
            raise
        except Exception as exc:
            raise ModelUnavailableError(
                f"Unable to load reranker model {self.model_name!r}: {exc}",
                code="reranker_model_load_failed",
                context={
                    "model_name": self.model_name,
                    "cache_dir": factory_kwargs["cache_dir"],
                    "local_files_only": self._settings.reranker_local_only,
                },
                retryable=True,
            ) from exc
        self._ranker = loaded_ranker
        return loaded_ranker


_SHARED_RERANKER_LOCK = threading.Lock()
_SHARED_RERANKERS: dict[tuple[object, ...], FlashRankAdapter] = {}


def get_shared_reranker(settings: MagallanSettings | None = None) -> FlashRankAdapter:
    """Return a shared thread-safe FlashRankAdapter singleton keyed by reranker settings."""
    effective = settings or load_settings()
    cache_key: tuple[object, ...] = (
        effective.reranker_model,
        effective.rerank_top_k,
        effective.rerank_max_tokens,
        effective.rerank_max_chars,
        effective.reranker_cache_dir,
        effective.reranker_local_only,
        effective.onnx_threads,
    )
    with _SHARED_RERANKER_LOCK:
        existing = _SHARED_RERANKERS.get(cache_key)
        if existing is None:
            existing = FlashRankAdapter(settings=effective)
            _SHARED_RERANKERS[cache_key] = existing
        return existing


def clear_shared_rerankers() -> None:
    """Close and evict all cached shared reranker singletons cleanly."""
    with _SHARED_RERANKER_LOCK:
        cached_adapters = list(_SHARED_RERANKERS.values())
        _SHARED_RERANKERS.clear()
    for adapter in cached_adapters:
        adapter.close()
