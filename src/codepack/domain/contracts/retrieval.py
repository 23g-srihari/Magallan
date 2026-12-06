"""Immutable lexical search and exact code-location contracts."""

from pydantic import Field, field_validator

from codepack.domain.contracts.base import (
    CodePackContract,
    normalize_repo_path,
    require_finite_score,
    require_non_blank,
)
from codepack.domain.contracts.models import FileSkeleton, SymbolChunk


class FtsSymbolHit(CodePackContract):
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


class FtsSkeletonHit(CodePackContract):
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


class CodeLocation(CodePackContract):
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
