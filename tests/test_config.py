"""Exhaustive unit and edge-case tests for Magallan central settings."""

from datetime import UTC

import pytest
from pydantic import ValidationError

from magallan import (
    ConfigurationError,
    MagallanError,
    MagallanSettings,
    load_settings,
    utc_now,
)
from magallan.config import (
    DEFAULT_BUSY_TIMEOUT_MS,
    DEFAULT_DB_RELATIVE_PATH,
    DEFAULT_DEBOUNCE_MS,
    DEFAULT_EMBEDDING_BATCH_SIZE,
    DEFAULT_EMBEDDING_DIM,
    DEFAULT_EMBEDDING_MAX_CHARS,
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_IVF_THRESHOLD_CHUNKS,
    DEFAULT_MAX_FILE_BYTES,
    DEFAULT_MAX_TOKENS,
    DEFAULT_ONNX_THREADS,
    DEFAULT_RERANK_MAX_CHARS,
    DEFAULT_RERANK_MAX_TOKENS,
    DEFAULT_RERANK_TOP_K,
    DEFAULT_RERANKER_MODEL,
    DEFAULT_RRF_K,
)


def test_default_settings_match_named_constants() -> None:
    """Verify default settings lock onto named Step 5.1/5.2 budget constants cleanly."""
    settings = load_settings()
    assert settings.db_relative_path == DEFAULT_DB_RELATIVE_PATH
    assert settings.max_tokens == DEFAULT_MAX_TOKENS
    assert settings.max_file_bytes == DEFAULT_MAX_FILE_BYTES
    assert settings.busy_timeout_ms == DEFAULT_BUSY_TIMEOUT_MS
    assert settings.debounce_ms == DEFAULT_DEBOUNCE_MS
    assert settings.embedding_model == DEFAULT_EMBEDDING_MODEL
    assert settings.embedding_dim == DEFAULT_EMBEDDING_DIM
    assert settings.embedding_batch_size == DEFAULT_EMBEDDING_BATCH_SIZE == 4
    assert settings.embedding_max_chars == DEFAULT_EMBEDDING_MAX_CHARS == 400
    assert settings.onnx_threads == DEFAULT_ONNX_THREADS == 2
    assert settings.reranker_model == DEFAULT_RERANKER_MODEL
    assert settings.rerank_top_k == DEFAULT_RERANK_TOP_K == 15
    assert settings.rerank_max_tokens == DEFAULT_RERANK_MAX_TOKENS == 192
    assert settings.rerank_max_chars == DEFAULT_RERANK_MAX_CHARS == 600
    assert settings.rrf_k == DEFAULT_RRF_K
    assert settings.ivf_threshold_chunks == DEFAULT_IVF_THRESHOLD_CHUNKS


def test_settings_are_frozen_and_forbid_mutation() -> None:
    """Reject attribute mutation on frozen MagallanSettings -> expect ValidationError."""
    settings = MagallanSettings()
    with pytest.raises(ValidationError):
        settings.max_tokens = 1500


def test_load_settings_rejects_unknown_fields() -> None:
    """Reject unknown settings keys cleanly with ConfigurationError."""
    with pytest.raises(ConfigurationError) as exc_info:
        load_settings({"unknown_flag": True})
    assert isinstance(exc_info.value, MagallanError)


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("max_tokens", 0),
        ("max_tokens", -500),
        ("max_tokens", 255),
        ("max_tokens", 32001),
        ("max_tokens", True),
        ("max_tokens", "3000"),
        ("max_file_bytes", 1023),
        ("busy_timeout_ms", 99),
        ("debounce_ms", 19),
        ("embedding_dim", 0),
        ("embedding_dim", 385),
        ("embedding_batch_size", 0),
        ("embedding_batch_size", 129),
        ("embedding_batch_size", True),
        ("embedding_max_chars", 63),
        ("embedding_max_chars", False),
        ("onnx_threads", 0),
        ("onnx_threads", 9),
        ("onnx_threads", True),
        ("rerank_top_k", 0),
        ("rerank_top_k", 101),
        ("rerank_top_k", True),
        ("rerank_max_tokens", 15),
        ("rerank_max_tokens", False),
        ("rerank_max_chars", 63),
        ("rerank_max_chars", True),
        ("rrf_k", 0),
        ("ivf_threshold_chunks", 999),
    ],
)
def test_numeric_boundary_and_strict_type_validation(
    field_name: str,
    invalid_value: object,
) -> None:
    """Enforce strict integer types and bounds across Step 5.1/5.2 limits -> raise."""
    with pytest.raises(ConfigurationError):
        load_settings({field_name: invalid_value})


@pytest.mark.parametrize("field_name", ["db_relative_path", "embedding_model", "reranker_model"])
@pytest.mark.parametrize("blank_text", ["", "   ", "\t\n"])
def test_blank_string_fields_are_rejected(field_name: str, blank_text: str) -> None:
    """Reject empty or whitespace-only configuration strings cleanly."""
    with pytest.raises(ConfigurationError):
        load_settings({field_name: blank_text})


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "/tmp/index.db",
        "\\var\\index.db",
        "C:\\temp\\index.db",
        "D:index.db",
        "../outside.db",
        ".magallan/../../outside.db",
        "\\\\server\\share\\index.db",
    ],
)
def test_unsafe_db_relative_paths_are_rejected(unsafe_path: str) -> None:
    """Block traversal, drive letters, and absolute DB relative paths -> raise."""
    with pytest.raises(ConfigurationError):
        load_settings({"db_relative_path": unsafe_path})


def test_windows_relative_db_path_normalizes_to_posix() -> None:
    """Normalize Windows backslashes in db_relative_path into POSIX slashes."""
    settings = load_settings({"db_relative_path": ".magallan\\custom\\index.db"})
    assert settings.db_relative_path == ".magallan/custom/index.db"


def test_load_settings_applies_valid_overrides() -> None:
    """Apply explicit valid overrides across token and Step 5.1/5.2 rerank caps."""
    settings = load_settings(
        {
            "max_tokens": 2000,
            "embedding_batch_size": 32,
            "onnx_threads": 2,
            "rerank_top_k": 12,
            "rerank_max_tokens": 192,
            "rerank_max_chars": 600,
        }
    )
    assert settings.max_tokens == 2000
    assert settings.embedding_batch_size == 32
    assert settings.onnx_threads == 2
    assert settings.rerank_top_k == 12
    assert settings.rerank_max_tokens == 192
    assert settings.rerank_max_chars == 600


def test_utc_now_returns_timezone_aware_utc_datetime() -> None:
    """Return timezone-aware UTC timestamp from utc_now clock helper."""
    timestamp = utc_now()
    assert timestamp.tzinfo is UTC
