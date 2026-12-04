"""Centralized configuration settings and domain boundary constants for CodePack."""

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import PurePosixPath, PureWindowsPath

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

DEFAULT_MAX_TOKENS = 3000
MIN_PACK_TOKENS = 256
MAX_PACK_TOKENS = 32000
DEFAULT_TOKEN_ENCODING = "cl100k_base"
DEFAULT_MAX_FILE_BYTES = 1_048_576
MIN_FILE_BYTES = 1024
DEFAULT_SYMBOL_MAX_TOKENS = 400
MIN_SYMBOL_MAX_TOKENS = 64
DEFAULT_SKELETON_MAX_TOKENS = 1500
MIN_SKELETON_TOKENS = 128
DEFAULT_BUSY_TIMEOUT_MS = 5000
MIN_BUSY_TIMEOUT_MS = 100
DEFAULT_DEBOUNCE_MS = 250
MIN_DEBOUNCE_MS = 20
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_EMBEDDING_DIM = 384
DEFAULT_EMBEDDING_BATCH_SIZE = 16
MAX_EMBEDDING_BATCH_SIZE = 128
DEFAULT_ONNX_THREADS = 1
MAX_ONNX_THREADS = 8
DEFAULT_RERANKER_MODEL = "ms-marco-TinyBERT-L-2-v2"
DEFAULT_RERANK_TOP_K = 20
MAX_RERANK_TOP_K = 100
DEFAULT_RERANK_MAX_TOKENS = 256
MIN_RERANK_MAX_TOKENS = 16
DEFAULT_RRF_K = 60
DEFAULT_IVF_THRESHOLD_CHUNKS = 150_000
MIN_IVF_THRESHOLD_CHUNKS = 1000
DEFAULT_DB_RELATIVE_PATH = ".codepack/index.db"


class CodePackError(Exception):
    """Base error raised across CodePack subsystems."""


class ConfigurationError(CodePackError):
    """Raised when configuration values violate invariant boundaries."""


class TokenizationError(CodePackError):
    """Raised when a token encoder cannot be loaded or applied."""


class ParsingError(CodePackError):
    """Raised when a source file cannot be decoded, validated, or parsed."""


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class CodePackSettings(BaseModel):
    """Immutable runtime settings governing indexing, retrieval, and token packing."""

    model_config = ConfigDict(frozen=True, extra="forbid", validate_assignment=True)

    db_relative_path: str = DEFAULT_DB_RELATIVE_PATH
    token_encoding: str = DEFAULT_TOKEN_ENCODING
    max_tokens: int = Field(
        default=DEFAULT_MAX_TOKENS,
        strict=True,
        ge=MIN_PACK_TOKENS,
        le=MAX_PACK_TOKENS,
    )
    max_file_bytes: int = Field(
        default=DEFAULT_MAX_FILE_BYTES,
        strict=True,
        ge=MIN_FILE_BYTES,
    )
    symbol_max_tokens: int = Field(
        default=DEFAULT_SYMBOL_MAX_TOKENS,
        strict=True,
        ge=MIN_SYMBOL_MAX_TOKENS,
    )
    skeleton_max_tokens: int = Field(
        default=DEFAULT_SKELETON_MAX_TOKENS,
        strict=True,
        ge=MIN_SKELETON_TOKENS,
    )
    busy_timeout_ms: int = Field(
        default=DEFAULT_BUSY_TIMEOUT_MS,
        strict=True,
        ge=MIN_BUSY_TIMEOUT_MS,
    )
    debounce_ms: int = Field(
        default=DEFAULT_DEBOUNCE_MS,
        strict=True,
        ge=MIN_DEBOUNCE_MS,
    )
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    embedding_dim: int = Field(default=DEFAULT_EMBEDDING_DIM, strict=True, ge=1)
    embedding_batch_size: int = Field(
        default=DEFAULT_EMBEDDING_BATCH_SIZE,
        strict=True,
        ge=1,
        le=MAX_EMBEDDING_BATCH_SIZE,
    )
    onnx_threads: int = Field(
        default=DEFAULT_ONNX_THREADS,
        strict=True,
        ge=1,
        le=MAX_ONNX_THREADS,
    )
    reranker_model: str = DEFAULT_RERANKER_MODEL
    rerank_top_k: int = Field(
        default=DEFAULT_RERANK_TOP_K,
        strict=True,
        ge=1,
        le=MAX_RERANK_TOP_K,
    )
    rerank_max_tokens: int = Field(
        default=DEFAULT_RERANK_MAX_TOKENS,
        strict=True,
        ge=MIN_RERANK_MAX_TOKENS,
    )
    rrf_k: int = Field(default=DEFAULT_RRF_K, strict=True, ge=1)
    ivf_threshold_chunks: int = Field(
        default=DEFAULT_IVF_THRESHOLD_CHUNKS,
        strict=True,
        ge=MIN_IVF_THRESHOLD_CHUNKS,
    )

    @field_validator("db_relative_path", "token_encoding", "embedding_model", "reranker_model")
    @classmethod
    def _reject_blank_text(cls, candidate_text: str) -> str:
        stripped_text = candidate_text.strip()
        if not stripped_text:
            raise ValueError("Configuration string field must not be blank.")
        return stripped_text

    @field_validator("db_relative_path")
    @classmethod
    def _ensure_safe_relative_db_path(cls, candidate_path: str) -> str:
        posix_candidate = candidate_path.replace("\\", "/")
        posix_path = PurePosixPath(posix_candidate)
        windows_path = PureWindowsPath(candidate_path)
        if (
            posix_path.is_absolute()
            or windows_path.is_absolute()
            or ".." in posix_path.parts
            or ":" in candidate_path
        ):
            raise ValueError("db_relative_path must be a safe relative path inside the repository.")
        return posix_path.as_posix()


def load_settings(overrides: Mapping[str, object] | None = None) -> CodePackSettings:
    """Validate and return immutable CodePackSettings from optional overrides."""
    try:
        return CodePackSettings.model_validate(dict(overrides or {}))
    except ValidationError as exc:
        raise ConfigurationError(f"Invalid CodePack settings: {exc}") from exc
