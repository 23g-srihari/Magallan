"""Immutable AST parse diagnostics and single-file output contracts."""

from pydantic import Field, model_validator

from codepack.domain.contracts.base import CodePackContract
from codepack.domain.contracts.models import DependencyEdge, FileSkeleton, SymbolChunk


class ParseDiagnostics(CodePackContract):
    """Structured telemetry describing parser truncation, encoding, and syntax fidelity."""

    parse_errors: int = Field(strict=True, ge=0, default=0)
    symbols_truncated: bool = False
    edges_truncated: bool = False
    skeleton_truncated: bool = False
    encoding_used: str = "utf-8"
    encoding_fallback: bool = False
    grammar_name: str = ""
    grammar_version: str = ""
    profile_name: str = ""
    profile_version: str = "1"
    partial_reasons: tuple[str, ...] = ()

    @property
    def is_partial(self) -> bool:
        """Return True when any parse error, encoding fallback, or limit truncation occurred."""
        return bool(
            self.parse_errors > 0
            or self.symbols_truncated
            or self.edges_truncated
            or self.skeleton_truncated
            or self.encoding_fallback
            or self.partial_reasons
        )


class ParsedFile(CodePackContract):
    """Immutable single-file AST parse output containing skeleton, symbols, and diagnostics."""

    file_skeleton: FileSkeleton
    symbols: tuple[SymbolChunk, ...] = ()
    edges: tuple[DependencyEdge, ...] = ()
    diagnostics: ParseDiagnostics = Field(default_factory=ParseDiagnostics)
    parse_errors: int = Field(strict=True, ge=0, default=0)
    is_partial: bool = False

    @model_validator(mode="after")
    def _synchronize_diagnostics(self) -> "ParsedFile":
        diag = self.diagnostics
        effective_errors = max(diag.parse_errors, self.parse_errors)
        effective_partial = diag.is_partial or self.is_partial or effective_errors > 0
        if diag.parse_errors != effective_errors or (effective_partial and not diag.is_partial):
            reasons = diag.partial_reasons
            if effective_partial and not diag.is_partial:
                reasons = (*reasons, "partial_parse")
            diag = diag.model_copy(
                update={"parse_errors": effective_errors, "partial_reasons": reasons}
            )
            object.__setattr__(self, "diagnostics", diag)
        object.__setattr__(self, "parse_errors", effective_errors)
        object.__setattr__(self, "is_partial", effective_partial)
        return self
