"""Additional edge-case, crash, and shared-cache tests for Step 5.1 FastEmbedAdapter."""

import inspect
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pytest
from fastembed import TextEmbedding

from magallan.adapters.embeddings import (
    FastEmbedAdapter,
    clear_shared_embedders,
    get_shared_embedder,
)
from magallan.config import load_settings
from magallan.domain.contracts import SymbolChunk, SymbolKind
from magallan.errors import ModelUnavailableError

DIGEST_A = "c" * 64


def _make_symbol(name: str = "verify_token", *, docstring: str = "") -> SymbolChunk:
    return SymbolChunk(
        symbol_id=f"src/auth.py::{name}",
        file_path="src/auth.py",
        language="python",
        kind=SymbolKind.FUNCTION,
        name=name,
        qualified_name=name,
        signature=f"def {name}(raw: str) -> bool",
        docstring=docstring,
        body=f"def {name}(raw: str) -> bool:\n    return validate(raw)",
        start_line=1,
        end_line=2,
        content_hash=DIGEST_A,
        token_count=10,
    )


class EdgeCaseBackend:
    """Configurable fake FastEmbed backend for mid-batch failure and query edge cases."""

    def __init__(
        self,
        *,
        dim: int = 8,
        fail_on_batch_index: int | None = None,
        query_outputs: list[list[object]] | None = None,
        passage_outputs: list[list[object]] | None = None,
    ) -> None:
        self.dim = dim
        self.fail_on_batch_index = fail_on_batch_index
        self.query_outputs = query_outputs
        self.passage_outputs = passage_outputs
        self.passage_batches: list[list[str]] = []

    def passage_embed(
        self, texts: Iterable[str], batch_size: int = 256, **kwargs: Any
    ) -> Iterable[Iterable[float]]:
        del batch_size, kwargs
        batch = list(texts)
        batch_index = len(self.passage_batches)
        self.passage_batches.append(batch)
        if self.fail_on_batch_index == batch_index:
            raise RuntimeError("transient ONNX batch failure")
        if self.passage_outputs is not None:
            return self.passage_outputs  # type: ignore[return-value]
        return [[float(len(text)), 1.0, *([0.0] * (self.dim - 2))] for text in batch]

    def query_embed(self, query: str | Iterable[str], **kwargs: Any) -> Iterable[Iterable[float]]:
        del query, kwargs
        if self.query_outputs is not None:
            return self.query_outputs  # type: ignore[return-value]
        return [[-3.0, 4.0, *([0.0] * (self.dim - 2))]]


def test_local_model_path_regular_file_raises_missing_dir_error(tmp_path: Path) -> None:
    """Reject a regular file passed as embedding_local_path with missing_local_model_dir."""
    model_file = tmp_path / "model.onnx"
    model_file.write_bytes(b"onnx-placeholder")
    settings = load_settings({"embedding_dim": 8, "embedding_local_path": str(model_file)})
    adapter = FastEmbedAdapter(settings=settings)
    with pytest.raises(ModelUnavailableError) as exc_info:
        adapter.embed_query("check file path rejection")
    assert exc_info.value.code == "missing_local_model_dir"


def test_mid_batch_failure_raises_clean_error_without_partial_results() -> None:
    """Abort multi-batch embedding cleanly when batch 2 fails after batch 1 succeeded."""
    backend = EdgeCaseBackend(dim=8, fail_on_batch_index=1)
    adapter = FastEmbedAdapter(
        settings=load_settings({"embedding_dim": 8, "embedding_batch_size": 2}),
        model_factory=lambda **_: backend,
    )
    symbols = [_make_symbol(f"fn_{idx}") for idx in range(5)]
    with pytest.raises(ModelUnavailableError) as exc_info:
        adapter.embed_symbols(symbols)
    assert exc_info.value.code == "symbol_embedding_failed"
    assert len(backend.passage_batches) == 2


@pytest.mark.parametrize(
    ("query_outputs", "expected_code"),
    [
        ([[1.0, *([0.0] * 7)], [0.0, 1.0, *([0.0] * 6)]], "embedding_batch_mismatch"),
        ([[float("nan"), 1.0, *([0.0] * 6)]], "invalid_embedding_output"),
        ([[float("inf"), 1.0, *([0.0] * 6)]], "invalid_embedding_output"),
        ([[True, 1.0, *([0.0] * 6)]], "invalid_embedding_output"),
        ([[0.0] * 8], "invalid_embedding_output"),
        ([[1e-200, *([0.0] * 7)]], "invalid_embedding_output"),
        ([[1.0, 0.0]], "invalid_embedding_output"),
        ([["bad-float", 1.0, *([0.0] * 6)]], "invalid_embedding_output"),
    ],
)
def test_query_embed_rejects_extra_vectors_bad_floats_and_underflow(
    query_outputs: list[list[object]], expected_code: str
) -> None:
    """Validate query outputs against extra rows, NaN/Inf/bool, subnormal underflow, and dims."""
    adapter = FastEmbedAdapter(
        settings=load_settings({"embedding_dim": 8}),
        model_factory=lambda **_: EdgeCaseBackend(dim=8, query_outputs=query_outputs),
    )
    with pytest.raises(ModelUnavailableError) as exc_info:
        adapter.embed_query("validate vector guard")
    assert exc_info.value.code == expected_code


def test_negative_vector_normalizes_and_symbol_cards_respect_max_chars() -> None:
    """Preserve negative unit signs and strictly cap Short Cards sent to passage_embed."""
    backend = EdgeCaseBackend(dim=8)
    adapter = FastEmbedAdapter(
        settings=load_settings({"embedding_dim": 8, "embedding_max_chars": 96}),
        model_factory=lambda **_: backend,
    )
    query_vec = adapter.embed_query("negative direction")
    assert query_vec == pytest.approx((-0.6, 0.8, *([0.0] * 6)), abs=1e-6)

    noisy_doc = "Summarize " + ("long_token " * 30)
    adapter.embed_symbols([_make_symbol("long_fn", docstring=noisy_doc)])
    sent_card = backend.passage_batches[0][0]
    assert len(sent_card) <= 96
    assert sent_card.startswith("Language: python")


def test_shared_embedder_cache_keys_isolate_settings_and_kwargs_match_fastembed(
    tmp_path: Path,
) -> None:
    """Isolate shared singletons by full config key and verify TextEmbedding API alignment."""
    clear_shared_embedders()
    s_batch2 = load_settings({"embedding_dim": 384, "embedding_batch_size": 2, "onnx_threads": 2})
    s_batch4 = load_settings({"embedding_dim": 384, "embedding_batch_size": 4, "onnx_threads": 2})
    s_threads4 = load_settings({"embedding_dim": 384, "embedding_batch_size": 2, "onnx_threads": 4})

    a1 = get_shared_embedder(s_batch2)
    a2 = get_shared_embedder(s_batch4)
    a3 = get_shared_embedder(s_threads4)
    assert a1 is not a2
    assert a1 is not a3
    assert a2 is not a3
    clear_shared_embedders()

    cache_dir = tmp_path / "cache"
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    adapter = FastEmbedAdapter(
        settings=load_settings(
            {
                "embedding_dim": 384,
                "embedding_cache_dir": str(cache_dir),
                "embedding_local_path": str(local_dir),
            }
        )
    )
    built_kwargs = adapter._build_factory_kwargs()
    sig = inspect.signature(TextEmbedding.__init__)
    accepts_var_kw = any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in sig.parameters.values()
    )
    assert accepts_var_kw
    for expected_key in ("model_name", "threads", "providers", "cache_dir"):
        assert expected_key in sig.parameters
        assert expected_key in built_kwargs
    assert hasattr(TextEmbedding, "passage_embed")
    assert hasattr(TextEmbedding, "query_embed")
