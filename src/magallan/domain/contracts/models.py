"""Immutable domain models flowing across parsing, storage, retrieval, and packing."""

from datetime import datetime
from hashlib import sha256

from pydantic import Field, field_validator, model_validator

from magallan.domain.contracts.base import (
    EdgeKind,
    IndexStatusReason,
    MagallanContract,
    ResolutionStatus,
    SymbolKind,
    normalize_repo_path,
    require_finite_score,
    require_non_blank,
    require_sha256_hex,
    require_strict_int,
    require_utc_datetime,
)

SYMBOL_KEY_DIGEST_CHARS = 12


def build_symbol_id(file_path: str, qualified_name: str, occurrence: int = 1) -> str:
    """Build a deterministic, line-shift-immune identifier for a parsed AST symbol."""
    checked_occurrence = require_strict_int(occurrence, "Symbol occurrence", minimum=1)
    normalized_path = normalize_repo_path(file_path)
    clean_name = require_non_blank(qualified_name, "qualified_name")
    if checked_occurrence == 1:
        return f"{normalized_path}::{clean_name}"
    return f"{normalized_path}::{clean_name}#{checked_occurrence}"


def build_symbol_key(
    file_path: str,
    qualified_name: str,
    kind: SymbolKind,
    signature: str,
    occurrence: int = 1,
) -> str:
    """Build an overload-stable key combining kind and normalized signature hash."""
    checked_occurrence = require_strict_int(occurrence, "Symbol occurrence", minimum=1)
    normalized_path = normalize_repo_path(file_path)
    clean_name = require_non_blank(qualified_name, "qualified_name")
    clean_signature = " ".join(signature.split())
    sig_payload = f"{kind.value}\x00{clean_signature}".encode()
    sig_tag = sha256(sig_payload).hexdigest()[:SYMBOL_KEY_DIGEST_CHARS]
    base_key = f"{normalized_path}::{clean_name}[{kind.value}:{sig_tag}]"
    if checked_occurrence == 1:
        return base_key
    return f"{base_key}#{checked_occurrence}"


class SymbolChunk(MagallanContract):
    """Intact AST symbol unit preserving full signature, docstring, and source body."""

    symbol_id: str
    symbol_key: str = ""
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
    part_index: int | None = Field(default=None, strict=True, ge=1)
    part_count: int | None = Field(default=None, strict=True, ge=1)
    is_partial: bool = False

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
    def _validate_chunk_invariants(self) -> "SymbolChunk":
        if self.end_line < self.start_line:
            raise ValueError("end_line must be >= start_line.")
        if not self.symbol_id.startswith(f"{self.file_path}::"):
            raise ValueError("symbol_id must begin with normalized file_path:: prefix.")
        if self.part_index is not None and (
            self.part_count is None or self.part_index > self.part_count
        ):
            raise ValueError("part_index requires part_count >= part_index.")
        if not self.symbol_key:
            default_key = build_symbol_key(
                self.file_path, self.qualified_name, self.kind, self.signature
            )
            object.__setattr__(self, "symbol_key", default_key)
        return self


class FileSkeleton(MagallanContract):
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


class DependencyEdge(MagallanContract):
    """Directed syntactic dependency from a source symbol to an imported or called target."""

    source_file: str
    source_symbol: str
    target_name: str
    target_file: str | None = None
    kind: EdgeKind
    line_number: int = Field(strict=True, ge=1)
    resolution_status: ResolutionStatus | None = None
    confidence: float = 1.0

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

    @field_validator("confidence", mode="before")
    @classmethod
    def _validate_confidence(cls, candidate_confidence: object) -> float:
        bounded = require_finite_score(candidate_confidence)
        if bounded < 0.0 or bounded > 1.0:
            raise ValueError("confidence must fall within [0.0, 1.0].")
        return bounded

    @model_validator(mode="after")
    def _validate_resolution_consistency(self) -> "DependencyEdge":
        if self.resolution_status is None:
            inferred = (
                ResolutionStatus.RESOLVED
                if self.target_file is not None
                else ResolutionStatus.EXTERNAL
            )
            object.__setattr__(self, "resolution_status", inferred)
        elif self.resolution_status == ResolutionStatus.RESOLVED and self.target_file is None:
            raise ValueError("Resolved dependency edge must provide target_file.")
        return self


class SearchHit(MagallanContract):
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


class PackedContext(MagallanContract):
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
        symbol_ids = [chunk.symbol_id for chunk in self.symbols]
        if len(symbol_ids) != len(set(symbol_ids)):
            raise ValueError("PackedContext symbols must not contain duplicate symbol_id values.")
        skeleton_paths = [skel.file_path for skel in self.skeletons]
        if len(skeleton_paths) != len(set(skeleton_paths)):
            raise ValueError("PackedContext skeletons must not contain duplicate file_path values.")
        minimum_tokens = sum(chunk.token_count for chunk in self.symbols) + sum(
            skel.token_count for skel in self.skeletons
        )
        if self.total_tokens < minimum_tokens:
            raise ValueError("total_tokens must cover included symbol and skeleton tokens.")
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


class IndexHealth(MagallanContract):
    """Current availability, integrity, and embedding progress of the local index."""

    db_exists: bool
    is_healthy: bool
    total_files: int = Field(strict=True, ge=0)
    total_symbols: int = Field(strict=True, ge=0)
    embedded_symbols: int = Field(strict=True, ge=0)
    last_synced_at: datetime | None = None
    status_reason: IndexStatusReason | None = None

    @field_validator("last_synced_at")
    @classmethod
    def _validate_last_synced_at(cls, candidate_timestamp: datetime | None) -> datetime | None:
        if candidate_timestamp is None:
            return None
        return require_utc_datetime(candidate_timestamp)

    @model_validator(mode="after")
    def _validate_health_invariants(self) -> "IndexHealth":
        if self.is_healthy and not self.db_exists:
            raise ValueError("is_healthy cannot be True when db_exists is False.")
        if self.embedded_symbols > self.total_symbols:
            raise ValueError("embedded_symbols must not exceed total_symbols.")
        return self


class FileSyncResult(MagallanContract):
    """Summary of line-shift diff actions and embedding work after syncing one file."""

    file_path: str
    was_unchanged: bool
    unchanged_count: int = Field(strict=True, ge=0)
    shifted_count: int = Field(strict=True, ge=0)
    upserted_count: int = Field(strict=True, ge=0)
    deleted_count: int = Field(strict=True, ge=0)
    embedding_queue_ids: tuple[str, ...] = ()

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, candidate_path: str) -> str:
        return normalize_repo_path(candidate_path)
