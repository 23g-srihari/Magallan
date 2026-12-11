"""Pure FTS5 dual-column tokenization, safe query building, and line matching."""

from magallan.domain.contracts import (
    CodeLocation,
    FileSkeleton,
    MagallanContract,
    SymbolChunk,
)
from magallan.domain.tokenization import split_identifier, tokenize_code_text
from magallan.domain.tokenization.identifiers import COMPOUND_TOKEN_PATTERN

CONVERSATIONAL_STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "not",
        "of",
        "on",
        "or",
        "please",
        "that",
        "the",
        "this",
        "to",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "your",
    }
)


class FtsQueryPlan(MagallanContract):
    """Safe FTS5 MATCH clauses for strict AND lookup and ranked OR backfill."""

    strict_match: str
    broad_match: str
    search_terms: tuple[str, ...]


def _quote_fts_term(term: str) -> str:
    escaped = term.replace('"', '""')
    return f'"{escaped}"'


def format_symbol_fts_fields(symbol: SymbolChunk) -> tuple[str, str, str, str, str]:
    """Return weighted raw and code-split fields for indexing one SymbolChunk in FTS5."""
    raw_text = f"{symbol.docstring}\n{symbol.body}".strip()
    split_source = (
        f"{symbol.file_path} {symbol.qualified_name} "
        f"{symbol.signature} {symbol.docstring} {symbol.body}"
    )
    split_tokens = " ".join(tokenize_code_text(split_source))
    return (
        symbol.qualified_name,
        symbol.file_path,
        symbol.signature,
        raw_text,
        split_tokens,
    )


def format_skeleton_fts_fields(skeleton: FileSkeleton) -> tuple[str, str, str]:
    """Return weighted raw and code-split fields for indexing one FileSkeleton in FTS5."""
    split_tokens = " ".join(tokenize_code_text(f"{skeleton.file_path} {skeleton.skeleton_text}"))
    return skeleton.file_path, skeleton.skeleton_text, split_tokens


def _build_single_term_plan(single_term: str) -> FtsQueryPlan:
    sub_tokens = list(dict.fromkeys(split_identifier(single_term)))
    strict_match = _quote_fts_term(single_term)
    if len(sub_tokens) > 1:
        broad_match = " AND ".join(_quote_fts_term(token) for token in sub_tokens)
    else:
        broad_match = strict_match
    return FtsQueryPlan(
        strict_match=strict_match,
        broad_match=broad_match,
        search_terms=(single_term,),
    )


def build_fts_query_plan(raw_query: str) -> FtsQueryPlan | None:
    """Parse user query text into injection-safe strict AND and broad fallback expressions."""
    if not raw_query or not raw_query.strip():
        return None
    raw_compounds: dict[str, None] = {}
    for match in COMPOUND_TOKEN_PATTERN.finditer(raw_query):
        cleaned = match.group(0).strip("_").lower()
        if cleaned:
            raw_compounds.setdefault(cleaned, None)
    if not raw_compounds:
        return None
    ordered_compounds = list(raw_compounds.keys())
    meaningful = [tok for tok in ordered_compounds if tok not in CONVERSATIONAL_STOP_WORDS]
    strict_terms = meaningful or ordered_compounds
    if len(strict_terms) == 1:
        return _build_single_term_plan(strict_terms[0])
    broad_terms: dict[str, None] = {}
    for term in strict_terms:
        broad_terms.setdefault(term, None)
        for sub_token in split_identifier(term):
            if sub_token not in CONVERSATIONAL_STOP_WORDS:
                broad_terms.setdefault(sub_token, None)
    strict_match = " AND ".join(_quote_fts_term(term) for term in strict_terms)
    broad_match = " OR ".join(_quote_fts_term(term) for term in broad_terms)
    return FtsQueryPlan(
        strict_match=strict_match,
        broad_match=broad_match,
        search_terms=tuple(broad_terms.keys()),
    )


def _strip_part_header_lines(symbol: SymbolChunk) -> list[str]:
    prefix = f"{symbol.signature}\n...\n"
    raw_body = symbol.body
    if symbol.part_index is not None and raw_body.startswith(prefix):
        raw_body = raw_body[len(prefix) :]
    return raw_body.splitlines()


def extract_symbol_line_hits(
    symbol: SymbolChunk,
    search_terms: tuple[str, ...],
    score: float,
    seen_coords: set[tuple[str, int]],
) -> list[CodeLocation]:
    """Extract pinpoint file-and-line matches inside an FTS-matched SymbolChunk."""
    locations: list[CodeLocation] = []
    if symbol.part_index is None and symbol.part_count is not None:
        return locations
    lines = _strip_part_header_lines(symbol)
    for offset, line in enumerate(lines):
        lowered = line.lower()
        if not any(term in lowered for term in search_terms):
            continue
        coord = (symbol.file_path, symbol.start_line + offset)
        if coord in seen_coords:
            continue
        seen_coords.add(coord)
        locations.append(
            CodeLocation(
                file_path=symbol.file_path,
                line_number=coord[1],
                symbol_id=symbol.symbol_id,
                line_text=line.strip(),
                score=score,
            )
        )
    return locations


def extract_skeleton_line_hits(
    skeleton: FileSkeleton,
    search_terms: tuple[str, ...],
    score: float,
    seen_coords: set[tuple[str, int]],
) -> list[CodeLocation]:
    """Extract fallback file-and-line matches from a matched FileSkeleton outline."""
    locations: list[CodeLocation] = []
    for offset, line in enumerate(skeleton.skeleton_text.splitlines(), start=1):
        lowered = line.lower()
        if not any(term in lowered for term in search_terms):
            continue
        coord = (skeleton.file_path, offset)
        if coord in seen_coords:
            continue
        seen_coords.add(coord)
        locations.append(
            CodeLocation(
                file_path=skeleton.file_path,
                line_number=offset,
                symbol_id=None,
                line_text=line.strip(),
                score=score,
            )
        )
    return locations
