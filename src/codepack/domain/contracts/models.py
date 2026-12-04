"""Immutable domain models flowing across parsing, storage, retrieval, and packing."""

from datetime import datetime

from pydantic import Field, field_validator, model_validator

from codepack.domain.contracts.base import (
    CodePackContract,
    EdgeKind,
    SymbolKind,
    normalize_repo_path,
    require_finite_score,
    require_non_blank,
    require_sha256_hex,
    require_utc_datetime,
)


def build_symbol_id(file_path: str, qualified_name: str, occurrence: int = 1) -> str:
    """Build a deterministic, line-shift-immune identifier for a parsed AST symbol."""
    if isinstance(occurrence, bool) or occurrence < 1:
        raise ValueError("Symbol occurrence must be an integer >= 1.")
    normalized_path = normalize_repo_path(file_path)
    clean_name = require_non_blank(qualified_name, "qualified_name")
    if occurrence == 1:
        return f"{normalized_path}::{clean_name}"
    return f"{normalized_path}::{clean_name}#{occurrence}"


class SymbolChunk(CodePackContract):
    """Intact AST symbol unit preserving full signature, docstring, and source body."""

    symbol_id: str
    file_path: str
    language: str
    kind: SymbolKind
    name: str
    qualified_name: str
    signature: str
    docstring: str = ""
    body: str
    start_line: int = Field(strict=True, ge=1)
    end_line: int = Field(strict=True, ge=1)
    content_hash: str
    token_count: int = Field(strict=True, ge=0)
    parent_symbol_id: str | None = None

    @field_validator("symbol_id", "name", "qualified_name", "signature", "body")
    @classmethod
    def _validate_required_text(cls, candidate_text: str) -> str:
        return require_non_blank(candidate_text, "SymbolChunk text field")

    @field_validator("parent_symbol_id")
    @classmethod
    def _validate_optional_parent_id(cls, candidate_id: str | None) -> str | None:
        if candidate_id is None:
            return None
        return require_non_blank(candidate_id, "parent_symbol_id")

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, candidate_path: str) -> str:
        return normalize_repo_path(candidate_path)

    @field_validator("language")
    @classmethod
    def _validate_language(cls, candidate_language: str) -> str:
        return require_non_blank(candidate_language, "language").lower()

    @field_validator("content_hash")
    @classmethod
    def _validate_content_hash(cls, candidate_hash: str) -> str:
        return require_sha256_hex(candidate_hash)

    @model_validator(mode="after")
    def _validate_line_span(self) -> "SymbolChunk":
        if self.end_line < self.start_line:
            raise ValueError("end_line must be >= start_line.")
        return self


class FileSkeleton(CodePackContract):
    """Compressed file outline collapsing symbol bodies to '...' placeholders."""

    file_path: str
    language: str
    file_hash: str
    skeleton_text: str
    token_count: int = Field(strict=True, ge=0)
    line_count: int = Field(strict=True, ge=0)
    indexed_at: datetime

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, candidate_path: str) -> str:
        return normalize_repo_path(candidate_path)

    @field_validator("language")
    @classmethod
    def _validate_language(cls, candidate_language: str) -> str:
        return require_non_blank(candidate_language, "language").lower()

    @field_validator("file_hash")
    @classmethod
    def _validate_file_hash(cls, candidate_hash: str) -> str:
        return require_sha256_hex(candidate_hash)

    @field_validator("indexed_at")
    @classmethod
    def _validate_indexed_at(cls, candidate_timestamp: datetime) -> datetime:
        return require_utc_datetime(candidate_timestamp)


class DependencyEdge(CodePackContract):
    """Directed syntactic dependency from a source symbol to an imported or called target."""

    source_file: str
    source_symbol: str
    target_name: str
    target_file: str | None = None
    kind: EdgeKind
    line_number: int = Field(strict=True, ge=1)

    @field_validator("source_file")
    @classmethod
    def _validate_source_file(cls, candidate_path: str) -> str:
        return normalize_repo_path(candidate_path)

    @field_validator("target_file")
    @classmethod
    def _validate_target_file(cls, candidate_path: str | None) -> str | None:
        if candidate_path is None:
            return None
        return normalize_repo_path(candidate_path)

    @field_validator("source_symbol", "target_name")
    @classmethod
    def _validate_symbol_labels(cls, candidate_label: str) -> str:
        return require_non_blank(candidate_label, "DependencyEdge label")


class SearchHit(CodePackContract):
    """Hybrid retrieval candidate with lexical, semantic, RRF, and optional rerank scores."""

    symbol: SymbolChunk
    bm25_score: float
    vector_score: float
    rrf_score: float
    rerank_score: float | None = None
    final_score: float

    @field_validator("bm25_score", "vector_score", "rrf_score", "final_score", mode="before")
    @classmethod
    def _validate_required_score(cls, candidate_score: object) -> float:
        return require_finite_score(candidate_score)

    @field_validator("rerank_score", mode="before")
    @classmethod
    def _validate_optional_rerank_score(cls, candidate_score: object) -> float | None:
        if candidate_score is None:
            return None
        return require_finite_score(candidate_score)


class PackedContext(CodePackContract):
    """Budget-capped bundle of intact symbols, file skeletons, and dependency edges."""

    query: str
    symbols: tuple[SymbolChunk, ...] = ()
    skeletons: tuple[FileSkeleton, ...] = ()
    edges: tuple[DependencyEdge, ...] = ()
    total_tokens: int = Field(strict=True, ge=0)
    max_tokens: int = Field(strict=True, ge=1)
    naive_full_file_tokens: int = Field(strict=True, ge=0)

    @field_validator("query")
    @classmethod
    def _validate_query(cls, candidate_query: str) -> str:
        return require_non_blank(candidate_query, "query")

    @model_validator(mode="after")
    def _validate_token_budget(self) -> "PackedContext":
        if self.total_tokens > self.max_tokens:
            raise ValueError("total_tokens must not exceed max_tokens.")
        return self

    @property
    def token_savings_ratio(self) -> float:
        """Return the fraction of naive full-file tokens saved by packing."""
        if self.naive_full_file_tokens == 0:
            return 0.0
        raw_ratio = 1.0 - (self.total_tokens / self.naive_full_file_tokens)
        return max(0.0, raw_ratio)


class IndexHealth(CodePackContract):
    """Current availability, integrity, and embedding progress of the local index."""

    db_exists: bool
    is_healthy: bool
    total_files: int = Field(strict=True, ge=0)
    total_symbols: int = Field(strict=True, ge=0)
    embedded_symbols: int = Field(strict=True, ge=0)
    last_synced_at: datetime | None = None

    @field_validator("last_synced_at")
    @classmethod
    def _validate_last_synced_at(cls, candidate_timestamp: datetime | None) -> datetime | None:
        if candidate_timestamp is None:
            return None
        return require_utc_datetime(candidate_timestamp)

    @model_validator(mode="after")
    def _validate_symbol_counts(self) -> "IndexHealth":
        if self.embedded_symbols > self.total_symbols:
            raise ValueError("embedded_symbols must not exceed total_symbols.")
        return self
