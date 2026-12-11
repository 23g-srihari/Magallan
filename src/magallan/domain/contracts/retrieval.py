"""Immutable lexical search, exact code-location, rerank, and quantized vector contracts."""

import math

from pydantic import Field, field_validator, model_validator

from magallan.domain.contracts.base import (
    MagallanContract,
    normalize_repo_path,
    require_finite_score,
    require_non_blank,
)
from magallan.domain.contracts.models import FileSkeleton, SymbolChunk


class FtsSymbolHit(MagallanContract):
    """Ranked FTS5 lexical match for an indexed AST symbol chunk."""

    symbol: SymbolChunk
    bm25_score: float

    @field_validator("bm25_score", mode="before")
    @classmethod
    def _validate_bm25_score(cls, candidate_score: object) -> float:
        score = require_finite_score(candidate_score)
        if score < 0.0:
            raise ValueError("bm25_score must be >= 0.0.")
        return score


class FtsSkeletonHit(MagallanContract):
    """Ranked FTS5 lexical match for an indexed collapsed file skeleton."""

    file_skeleton: FileSkeleton
    bm25_score: float

    @field_validator("bm25_score", mode="before")
    @classmethod
    def _validate_bm25_score(cls, candidate_score: object) -> float:
        score = require_finite_score(candidate_score)
        if score < 0.0:
            raise ValueError("bm25_score must be >= 0.0.")
        return score


class CodeLocation(MagallanContract):
    """Exact file-and-line match returned for compact repo-wide symbol/token lookups."""

    file_path: str
    line_number: int = Field(strict=True, ge=1)
    symbol_id: str | None = None
    line_text: str
    score: float

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, candidate_path: str) -> str:
        return normalize_repo_path(candidate_path)

    @field_validator("symbol_id")
    @classmethod
    def _validate_optional_symbol_id(cls, candidate_id: str | None) -> str | None:
        if candidate_id is None:
            return None
        return require_non_blank(candidate_id, "symbol_id")

    @field_validator("score", mode="before")
    @classmethod
    def _validate_score(cls, candidate_score: object) -> float:
        score = require_finite_score(candidate_score)
        if score < 0.0:
            raise ValueError("score must be >= 0.0.")
        return score


class QuantizedVectorPair(MagallanContract):
    """Packed 1-bit coarse and int8 fine byte representations of one embedding vector."""

    bit_vector: bytes
    int8_vector: bytes
    dimension: int = Field(strict=True, ge=8)

    @model_validator(mode="after")
    def _validate_packed_byte_lengths(self) -> "QuantizedVectorPair":
        if self.dimension % 8 != 0:
            raise ValueError("dimension must be divisible by 8.")
        if len(self.bit_vector) != self.dimension // 8:
            raise ValueError("bit_vector byte length must equal dimension // 8.")
        if len(self.int8_vector) != self.dimension:
            raise ValueError("int8_vector byte length must equal dimension.")
        return self


class SymbolVectorInput(MagallanContract):
    """Validated floating-point embedding vector bound to one indexed symbol_id."""

    symbol_id: str
    values: tuple[float, ...]

    @field_validator("symbol_id")
    @classmethod
    def _validate_symbol_id(cls, candidate_id: str) -> str:
        return require_non_blank(candidate_id, "symbol_id")

    @field_validator("values", mode="before")
    @classmethod
    def _validate_finite_vector_elements(cls, candidate_values: object) -> tuple[float, ...]:
        if not isinstance(candidate_values, (tuple, list)):
            raise TypeError("values must be a sequence of finite numeric components.")
        if not candidate_values:
            raise ValueError("values must not be empty.")
        cleaned: list[float] = []
        for component in candidate_values:
            if isinstance(component, bool) or not isinstance(component, (int, float)):
                raise ValueError("Vector components must be int or float, never bool.")
            numeric = float(component)
            if not math.isfinite(numeric):
                raise ValueError("Vector components must be finite numbers.")
            cleaned.append(numeric)
        return tuple(cleaned)


class VectorSearchHit(MagallanContract):
    """Ranked two-pass semantic match carrying exact int8 cosine and bit Hamming distance."""

    symbol_id: str
    cosine_similarity: float
    hamming_distance: int = Field(strict=True, ge=0)

    @field_validator("symbol_id")
    @classmethod
    def _validate_symbol_id(cls, candidate_id: str) -> str:
        return require_non_blank(candidate_id, "symbol_id")

    @field_validator("cosine_similarity", mode="before")
    @classmethod
    def _validate_cosine_similarity(cls, candidate_score: object) -> float:
        score = require_finite_score(candidate_score)
        if score < -1.0 or score > 1.0:
            raise ValueError("cosine_similarity must fall within [-1.0, 1.0].")
        return score


class RerankCandidate(MagallanContract):
    """Immutable candidate passage queued for cross-encoder relevance scoring."""

    candidate_id: str
    text: str

    @field_validator("candidate_id")
    @classmethod
    def _validate_candidate_id(cls, candidate_id: str) -> str:
        return require_non_blank(candidate_id, "candidate_id")

    @field_validator("text")
    @classmethod
    def _validate_text(cls, candidate_text: str) -> str:
        if not isinstance(candidate_text, str):
            raise TypeError("text must be a str.")
        if not candidate_text.strip():
            raise ValueError("text must not be blank.")
        return candidate_text


class RerankResult(MagallanContract):
    """Validated cross-encoder rerank output binding a candidate_id to score and 1-based rank."""

    candidate_id: str
    rerank_score: float
    rank: int = Field(strict=True, ge=1)

    @field_validator("candidate_id")
    @classmethod
    def _validate_candidate_id(cls, candidate_id: str) -> str:
        return require_non_blank(candidate_id, "candidate_id")

    @field_validator("rerank_score", mode="before")
    @classmethod
    def _validate_rerank_score(cls, candidate_score: object) -> float:
        return require_finite_score(candidate_score)
