"""Memory-capped FastEmbed ONNX adapter behind the Embedder Protocol boundary."""

import gc
import os
import threading
import warnings
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol

from fastembed import TextEmbedding

from magallan.config import MagallanSettings, load_settings
from magallan.domain.contracts import SymbolChunk, SymbolVectorInput
from magallan.domain.retrieval import (
    format_query_embedding_text,
    format_symbol_embedding_text,
    validate_and_normalize_vector,
)
from magallan.errors import ModelUnavailableError

CPU_PROVIDER = "CPUExecutionProvider"
GC_COLLECT_BATCH_INTERVAL = 16


class TextEmbeddingBackend(Protocol):
    """Minimal runtime duck-type interface required from FastEmbed TextEmbedding."""

    def passage_embed(self, texts: Iterable[str], **kwargs: Any) -> Iterable[Iterable[float]]: ...

    def query_embed(
        self, query: str | Iterable[str], **kwargs: Any
    ) -> Iterable[Iterable[float]]: ...


ModelFactory = Callable[..., TextEmbeddingBackend]


def _resolve_optional_dir(raw_path: str | None) -> str | None:
    if raw_path is None:
        return None
    return str(Path(raw_path).expanduser().resolve(strict=False))


def _default_model_factory(**kwargs: Any) -> TextEmbeddingBackend:
    os.environ.setdefault("HF_HUB_DISABLE_SHARED_BLOBS", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*HF_HUB_DISABLE_SYMLINKS_WARNING.*")
        return TextEmbedding(**kwargs)


def _dedupe_symbols_preserving_latest(symbols: Sequence[SymbolChunk]) -> tuple[SymbolChunk, ...]:
    latest_by_id: dict[str, SymbolChunk] = {}
    for symbol in symbols:
        if symbol.symbol_id in latest_by_id:
            del latest_by_id[symbol.symbol_id]
        latest_by_id[symbol.symbol_id] = symbol
    return tuple(latest_by_id.values())


def _extract_finite_unit_vector(
    raw_vector: Iterable[float],
    expected_dim: int,
    model_name: str,
) -> tuple[float, ...]:
    try:
        numeric_list: list[float] = []
        for component in raw_vector:
            if isinstance(component, bool):
                raise ValueError("Vector components must not be booleans.")
            numeric_list.append(float(component))
        return validate_and_normalize_vector(numeric_list, expected_dim)
    except (TypeError, ValueError) as exc:
        raise ModelUnavailableError(
            f"Model {model_name!r} returned invalid embedding output: {exc}",
            code="invalid_embedding_output",
            context={"model_name": model_name, "expected_dim": expected_dim},
            retryable=False,
        ) from exc


class FastEmbedAdapter:
    """Lazy thread-safe FastEmbed wrapper enforcing strict ONNX thread and RAM caps."""

    def __init__(
        self,
        settings: MagallanSettings | None = None,
        model_factory: ModelFactory | None = None,
        providers: Sequence[str] | None = None,
    ) -> None:
        self._settings = settings or load_settings()
        self._model_factory = model_factory or _default_model_factory
        self._providers = list(providers) if providers else [CPU_PROVIDER]
        self._model_lock = threading.RLock()
        self._model: TextEmbeddingBackend | None = None

    @property
    def model_name(self) -> str:
        """Return configured dense embedding model identifier."""
        return self._settings.embedding_model

    @property
    def embedding_dim(self) -> int:
        """Return configured embedding vector dimension."""
        return self._settings.embedding_dim

    def __enter__(self) -> "FastEmbedAdapter":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def is_loaded(self) -> bool:
        """Return True if the ONNX model session is currently initialized in RAM."""
        with self._model_lock:
            return self._model is not None

    def close(self) -> None:
        """Release the loaded ONNX session and trigger immediate garbage collection."""
        with self._model_lock:
            if self._model is not None:
                self._model = None
                gc.collect()

    def embed_symbols(
        self,
        symbols: Sequence[SymbolChunk],
        *,
        calls_hints_by_symbol_id: Mapping[str, Sequence[str]] | None = None,
    ) -> tuple[SymbolVectorInput, ...]:
        """Embed SymbolChunks in capped micro-batches returning validated L2 unit vectors."""
        if not symbols:
            return ()
        unique_symbols = _dedupe_symbols_preserving_latest(symbols)
        batch_size = self._settings.embedding_batch_size
        results: list[SymbolVectorInput] = []
        with self._model_lock:
            model = self._ensure_model_loaded()
            for batch_index, start_idx in enumerate(
                range(0, len(unique_symbols), batch_size), start=1
            ):
                batch_symbols = unique_symbols[start_idx : start_idx + batch_size]
                batch_vectors = self._embed_symbol_batch(
                    model, batch_symbols, calls_hints_by_symbol_id
                )
                results.extend(batch_vectors)
                if batch_index % GC_COLLECT_BATCH_INTERVAL == 0:
                    gc.collect()
        return tuple(results)

    def embed_query(self, query: str) -> tuple[float, ...]:
        """Embed a single natural-language or code search query cleanly."""
        formatted_query = format_query_embedding_text(
            query,
            max_chars=self._settings.embedding_max_chars,
        )
        with self._model_lock:
            model = self._ensure_model_loaded()
            try:
                raw_outputs = list(model.query_embed(formatted_query))
            except ModelUnavailableError:
                raise
            except Exception as exc:
                raise ModelUnavailableError(
                    f"Query embedding failed for model {self.model_name!r}: {exc}",
                    code="query_embedding_failed",
                    context={"model_name": self.model_name},
                    retryable=True,
                ) from exc
        if len(raw_outputs) != 1:
            raise ModelUnavailableError(
                f"Expected 1 query vector from {self.model_name!r}, got {len(raw_outputs)}.",
                code="embedding_batch_mismatch",
                context={"model_name": self.model_name, "returned": len(raw_outputs)},
                retryable=False,
            )
        return _extract_finite_unit_vector(raw_outputs[0], self.embedding_dim, self.model_name)

    def _embed_symbol_batch(
        self,
        model: TextEmbeddingBackend,
        batch_symbols: Sequence[SymbolChunk],
        calls_hints_by_symbol_id: Mapping[str, Sequence[str]] | None = None,
    ) -> list[SymbolVectorInput]:
        hints_map = calls_hints_by_symbol_id or {}
        formatted_texts = [
            format_symbol_embedding_text(
                symbol,
                max_chars=self._settings.embedding_max_chars,
                calls_hint=hints_map.get(symbol.symbol_id, ()),
            )
            for symbol in batch_symbols
        ]
        try:
            raw_vectors = list(
                model.passage_embed(formatted_texts, batch_size=len(formatted_texts))
            )
        except ModelUnavailableError:
            raise
        except Exception as exc:
            raise ModelUnavailableError(
                f"Batch symbol embedding failed for {self.model_name!r}: {exc}",
                code="symbol_embedding_failed",
                context={"model_name": self.model_name, "batch_size": len(formatted_texts)},
                retryable=True,
            ) from exc
        if len(raw_vectors) != len(batch_symbols):
            raise ModelUnavailableError(
                f"Batch count mismatch: sent {len(batch_symbols)}, got {len(raw_vectors)}.",
                code="embedding_batch_mismatch",
                context={"sent": len(batch_symbols), "received": len(raw_vectors)},
                retryable=False,
            )
        return [
            SymbolVectorInput(
                symbol_id=symbol.symbol_id,
                values=_extract_finite_unit_vector(raw_vec, self.embedding_dim, self.model_name),
            )
            for symbol, raw_vec in zip(batch_symbols, raw_vectors, strict=True)
        ]

    def _build_factory_kwargs(self) -> dict[str, Any]:
        resolved_cache = _resolve_optional_dir(self._settings.embedding_cache_dir)
        resolved_local = _resolve_optional_dir(self._settings.embedding_local_path)
        if resolved_local is not None:
            local_dir = Path(resolved_local)
            if not local_dir.exists() or not local_dir.is_dir():
                raise ModelUnavailableError(
                    f"Local embedding model directory does not exist: {local_dir}",
                    code="missing_local_model_dir",
                    context={"local_path": str(local_dir), "model_name": self.model_name},
                    retryable=False,
                )
        factory_kwargs: dict[str, Any] = {
            "model_name": self.model_name,
            "threads": self._settings.onnx_threads,
            "providers": list(self._providers),
            "enable_cpu_mem_arena": False,
            "local_files_only": self._settings.embedding_local_only,
        }
        if resolved_cache is not None:
            factory_kwargs["cache_dir"] = resolved_cache
        if resolved_local is not None:
            factory_kwargs["specific_model_path"] = resolved_local
        return factory_kwargs

    def _ensure_model_loaded(self) -> TextEmbeddingBackend:
        if self._model is not None:
            return self._model
        factory_kwargs = self._build_factory_kwargs()
        try:
            loaded_model = self._model_factory(**factory_kwargs)
        except ModelUnavailableError:
            raise
        except Exception as exc:
            hint_path = factory_kwargs.get("cache_dir") or factory_kwargs.get("specific_model_path")
            raise ModelUnavailableError(
                f"Unable to load embedding model {self.model_name!r}: {exc}",
                code="embedding_model_load_failed",
                context={
                    "model_name": self.model_name,
                    "cache_or_local_path": str(hint_path) if hint_path else "default_fastembed",
                    "local_files_only": self._settings.embedding_local_only,
                },
                retryable=True,
            ) from exc
        self._model = loaded_model
        return loaded_model


_SHARED_REGISTRY_LOCK = threading.Lock()
_SHARED_EMBEDDERS: dict[tuple[object, ...], FastEmbedAdapter] = {}


def get_shared_embedder(settings: MagallanSettings | None = None) -> FastEmbedAdapter:
    """Return a shared thread-safe FastEmbedAdapter singleton keyed by embedding settings."""
    effective = settings or load_settings()
    cache_key: tuple[object, ...] = (
        effective.embedding_model,
        effective.embedding_dim,
        effective.embedding_batch_size,
        effective.embedding_max_chars,
        effective.embedding_cache_dir,
        effective.embedding_local_path,
        effective.embedding_local_only,
        effective.onnx_threads,
    )
    with _SHARED_REGISTRY_LOCK:
        existing = _SHARED_EMBEDDERS.get(cache_key)
        if existing is None:
            existing = FastEmbedAdapter(settings=effective)
            _SHARED_EMBEDDERS[cache_key] = existing
        return existing


def clear_shared_embedders() -> None:
    """Close and evict all cached shared embedder singletons cleanly."""
    with _SHARED_REGISTRY_LOCK:
        cached_adapters = list(_SHARED_EMBEDDERS.values())
        _SHARED_EMBEDDERS.clear()
    for adapter in cached_adapters:
        adapter.close()
