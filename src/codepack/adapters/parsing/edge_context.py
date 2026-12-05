"""Shared immutable AST edge extraction context and validated edge builder."""

from dataclasses import dataclass

from tree_sitter import Node

from codepack.adapters.parsing.ast_helpers import slice_utf8
from codepack.domain.contracts import DependencyEdge, EdgeKind
from codepack.domain.parsing import GrammarProfile, LanguageSpec, resolve_relative_target_file


@dataclass(frozen=True, slots=True)
class EdgeExtractionContext:
    """Immutable per-file context shared across syntactic dependency extractors."""

    source_file: str
    spec: LanguageSpec
    source_bytes: bytes

    @property
    def profile(self) -> GrammarProfile:
        return self.spec.profile

    def text(self, node: Node) -> str:
        """Decode exact UTF-8 source text for an AST node."""
        return slice_utf8(self.source_bytes, node.start_byte, node.end_byte).strip()

    def resolve_import_path(self, import_spec: str, *, is_quoted: bool = False) -> str | None:
        """Resolve a repo-relative import string using LanguageSpec and GrammarProfile rules."""
        return resolve_relative_target_file(
            self.source_file,
            import_spec,
            is_quoted=is_quoted,
            default_extension=self.spec.default_import_extension,
            supports_quoted_local_include=self.profile.supports_quoted_local_include,
        )

    def build_edge(
        self,
        source_symbol: str,
        target_name: str,
        *,
        kind: EdgeKind,
        line_number: int,
        target_file: str | None = None,
    ) -> DependencyEdge | None:
        """Construct a validated DependencyEdge when target_name is non-empty."""
        cleaned_target = target_name.strip()
        if not cleaned_target:
            return None
        return DependencyEdge(
            source_file=self.source_file,
            source_symbol=source_symbol,
            target_name=cleaned_target,
            target_file=target_file,
            kind=kind,
            line_number=max(1, line_number),
        )
