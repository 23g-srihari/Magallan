"""Centralized configuration settings and domain boundary constants for Magallan."""

from collections.abc import Mapping
from pathlib import PurePosixPath, PureWindowsPath

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from magallan.clock import utc_now
from magallan.errors import (
    ConfigurationError,
    EncodingError,
    LimitExceededError,
    MagallanError,
    McpToolError,
    ModelUnavailableError,
    ParsingError,
    StorageError,
    TokenizationError,
    UnsupportedLanguageError,
)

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
DEFAULT_SQLITE_CACHE_KIB = 16_384
MIN_SQLITE_CACHE_KIB = 512
MAX_SQLITE_CACHE_KIB = 262_144
DEFAULT_SQLITE_MMAP_BYTES = 67_108_864
MAX_SQLITE_MMAP_BYTES = 536_870_912
DEFAULT_DEBOUNCE_MS = 250
MIN_DEBOUNCE_MS = 20
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_EMBEDDING_DIM = 384
BIT_PACK_GROUP_SIZE = 8
DEFAULT_EMBEDDING_BATCH_SIZE = 4
MAX_EMBEDDING_BATCH_SIZE = 128
DEFAULT_EMBEDDING_MAX_CHARS = 400
MIN_EMBEDDING_MAX_CHARS = 64
DEFAULT_ONNX_THREADS = 2
MAX_ONNX_THREADS = 8
DEFAULT_RERANKER_MODEL = "ms-marco-TinyBERT-L-2-v2"
DEFAULT_RERANK_TOP_K = 15
MAX_RERANK_TOP_K = 100
DEFAULT_RERANK_MAX_TOKENS = 192
MIN_RERANK_MAX_TOKENS = 16
DEFAULT_RERANK_MAX_CHARS = 600
MIN_RERANK_MAX_CHARS = 64
DEFAULT_RRF_K = 60
DEFAULT_VECTOR_OVERSAMPLE_FACTOR = 8
MIN_VECTOR_OVERSAMPLE_FACTOR = 1
MAX_VECTOR_OVERSAMPLE_FACTOR = 50
DEFAULT_VECTOR_MIN_CANDIDATES = 64
DEFAULT_IVF_THRESHOLD_CHUNKS = 150_000
MIN_IVF_THRESHOLD_CHUNKS = 1000
DEFAULT_DB_RELATIVE_PATH = ".magallan/index.db"
ASCII_PRINTABLE_MIN = 32
ASCII_DEL_CODE = 127

__all__ = [
    "BIT_PACK_GROUP_SIZE",
    "DEFAULT_BUSY_TIMEOUT_MS",
    "DEFAULT_DB_RELATIVE_PATH",
    "DEFAULT_DEBOUNCE_MS",
    "DEFAULT_EMBEDDING_BATCH_SIZE",
    "DEFAULT_EMBEDDING_DIM",
    "DEFAULT_EMBEDDING_MAX_CHARS",
    "DEFAULT_EMBEDDING_MODEL",
    "DEFAULT_IVF_THRESHOLD_CHUNKS",
    "DEFAULT_MAX_FILE_BYTES",
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_ONNX_THREADS",
    "DEFAULT_RERANKER_MODEL",
    "DEFAULT_RERANK_MAX_CHARS",
    "DEFAULT_RERANK_MAX_TOKENS",
    "DEFAULT_RERANK_TOP_K",
    "DEFAULT_RRF_K",
    "DEFAULT_SKELETON_MAX_TOKENS",
    "DEFAULT_SQLITE_CACHE_KIB",
    "DEFAULT_SQLITE_MMAP_BYTES",
    "DEFAULT_SYMBOL_MAX_TOKENS",
    "DEFAULT_TOKEN_ENCODING",
    "DEFAULT_VECTOR_MIN_CANDIDATES",
    "DEFAULT_VECTOR_OVERSAMPLE_FACTOR",
    "MAX_EMBEDDING_BATCH_SIZE",
    "MAX_ONNX_THREADS",
    "MAX_PACK_TOKENS",
    "MAX_RERANK_TOP_K",
    "MAX_SQLITE_CACHE_KIB",
    "MAX_SQLITE_MMAP_BYTES",
    "MAX_VECTOR_OVERSAMPLE_FACTOR",
    "MIN_BUSY_TIMEOUT_MS",
    "MIN_DEBOUNCE_MS",
    "MIN_EMBEDDING_MAX_CHARS",
    "MIN_FILE_BYTES",
    "MIN_IVF_THRESHOLD_CHUNKS",
    "MIN_PACK_TOKENS",
    "MIN_RERANK_MAX_CHARS",
    "MIN_RERANK_MAX_TOKENS",
    "MIN_SKELETON_TOKENS",
    "MIN_SQLITE_CACHE_KIB",
    "MIN_SYMBOL_MAX_TOKENS",
    "MIN_VECTOR_OVERSAMPLE_FACTOR",
    "ConfigurationError",
    "EncodingError",
    "LimitExceededError",
    "MagallanError",
    "MagallanSettings",
    "McpToolError",
    "ModelUnavailableError",
    "ParsingError",
    "StorageError",
    "TokenizationError",
    "UnsupportedLanguageError",
    "load_settings",
    "utc_now",
]


class MagallanSettings(BaseModel):
    """Immutable runtime settings governing indexing, retrieval, and token packing."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    db_relative_path: str = DEFAULT_DB_RELATIVE_PATH
    index_storage_dir: str | None = None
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
    sqlite_cache_kib: int = Field(
        default=DEFAULT_SQLITE_CACHE_KIB,
        strict=True,
        ge=MIN_SQLITE_CACHE_KIB,
        le=MAX_SQLITE_CACHE_KIB,
    )
    sqlite_mmap_bytes: int = Field(
        default=DEFAULT_SQLITE_MMAP_BYTES,
        strict=True,
        ge=0,
        le=MAX_SQLITE_MMAP_BYTES,
    )
    debounce_ms: int = Field(
        default=DEFAULT_DEBOUNCE_MS,
        strict=True,
        ge=MIN_DEBOUNCE_MS,
    )
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    embedding_dim: int = Field(default=DEFAULT_EMBEDDING_DIM, strict=True, ge=BIT_PACK_GROUP_SIZE)
    embedding_batch_size: int = Field(
        default=DEFAULT_EMBEDDING_BATCH_SIZE,
        strict=True,
        ge=1,
        le=MAX_EMBEDDING_BATCH_SIZE,
    )
    embedding_max_chars: int = Field(
        default=DEFAULT_EMBEDDING_MAX_CHARS,
        strict=True,
        ge=MIN_EMBEDDING_MAX_CHARS,
    )
    embedding_cache_dir: str | None = None
    embedding_local_path: str | None = None
    embedding_local_only: bool = Field(default=False, strict=True)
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
    rerank_max_chars: int = Field(
        default=DEFAULT_RERANK_MAX_CHARS,
        strict=True,
        ge=MIN_RERANK_MAX_CHARS,
    )
    reranker_cache_dir: str | None = None
    reranker_local_only: bool = Field(default=False, strict=True)
    rrf_k: int = Field(default=DEFAULT_RRF_K, strict=True, ge=1)
    vector_oversample_factor: int = Field(
        default=DEFAULT_VECTOR_OVERSAMPLE_FACTOR,
        strict=True,
        ge=MIN_VECTOR_OVERSAMPLE_FACTOR,
        le=MAX_VECTOR_OVERSAMPLE_FACTOR,
    )
    vector_min_candidates: int = Field(
        default=DEFAULT_VECTOR_MIN_CANDIDATES,
        strict=True,
        ge=1,
    )
    ivf_threshold_chunks: int = Field(
        default=DEFAULT_IVF_THRESHOLD_CHUNKS,
        strict=True,
        ge=MIN_IVF_THRESHOLD_CHUNKS,
    )

    @field_validator("db_relative_path", "token_encoding", "embedding_model", "reranker_model")
    @classmethod
    def _reject_blank_or_control_text(cls, candidate_text: str) -> str:
        if any(
            ord(char) < ASCII_PRINTABLE_MIN or ord(char) == ASCII_DEL_CODE
            for char in candidate_text
        ):
            raise ValueError("Configuration string field must not contain control characters.")
        stripped_text = candidate_text.strip()
        if not stripped_text:
            raise ValueError("Configuration string field must not be blank.")
        return stripped_text

    @field_validator(
        "index_storage_dir",
        "embedding_cache_dir",
        "embedding_local_path",
        "reranker_cache_dir",
    )
    @classmethod
    def _reject_blank_or_control_optional_path(cls, candidate_path: str | None) -> str | None:
        if candidate_path is None:
            return None
        if any(
            ord(char) < ASCII_PRINTABLE_MIN or ord(char) == ASCII_DEL_CODE
            for char in candidate_path
        ):
            raise ValueError("Optional path setting must not contain control characters.")
        stripped_path = candidate_path.strip()
        if not stripped_path:
            raise ValueError("Optional path setting must not be blank.")
        return stripped_path

    @field_validator("embedding_dim")
    @classmethod
    def _ensure_bit_packable_dimension(cls, candidate_dim: int) -> int:
        if candidate_dim % BIT_PACK_GROUP_SIZE != 0:
            raise ValueError("embedding_dim must be a positive multiple of 8.")
        return candidate_dim

    @field_validator("db_relative_path")
    @classmethod
    def _ensure_safe_relative_db_path(cls, candidate_path: str) -> str:
        posix_candidate = candidate_path.replace("\\", "/")
        posix_path = PurePosixPath(posix_candidate)
        windows_path = PureWindowsPath(candidate_path)
        if (
            posix_candidate.endswith("/")
            or posix_path.is_absolute()
            or windows_path.is_absolute()
            or ".." in posix_path.parts
            or ":" in candidate_path
            or not posix_path.parts
            or posix_path.name in {"", ".", ".."}
        ):
            raise ValueError("db_relative_path must be a safe relative file path.")
        return posix_path.as_posix()

    @model_validator(mode="after")
    def _validate_token_budget_hierarchy(self) -> "MagallanSettings":
        if self.symbol_max_tokens > self.max_tokens:
            raise ValueError("symbol_max_tokens must not exceed max_tokens.")
        if self.skeleton_max_tokens > self.max_tokens:
            raise ValueError("skeleton_max_tokens must not exceed max_tokens.")
        return self


def load_settings(overrides: Mapping[str, object] | None = None) -> MagallanSettings:
    """Validate and return immutable MagallanSettings from optional overrides."""
    try:
        return MagallanSettings.model_validate(dict(overrides or {}))
    except ValidationError as exc:
        raise ConfigurationError(f"Invalid Magallan settings: {exc}") from exc
