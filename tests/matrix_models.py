"""Shared immutable test-case contract for the 118-language AST matrix."""

from dataclasses import dataclass

from magallan.domain.contracts import EdgeKind, SymbolKind


@dataclass(frozen=True, slots=True)
class LanguageMatrixCase:
    """Native code fixture and 4-gate AST assertions for one registered language."""

    source: str
    expected_symbols: tuple[str, ...] = ()
    expect_collapse: bool = False
    expected_edges: tuple[tuple[EdgeKind, str], ...] = ()
    forbidden_symbols: tuple[str, ...] = ()
    forbidden_edges: tuple[tuple[EdgeKind, str], ...] = ()
    forbidden_kinds: tuple[SymbolKind, ...] = ()
