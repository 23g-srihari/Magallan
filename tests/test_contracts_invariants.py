"""Adversarial contract, error hierarchy, config cross-field, and numeric boundary tests."""

import unicodedata
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from codepack import (
    CodePackError,
    ConfigurationError,
    EncodingError,
    LimitExceededError,
    McpToolError,
    ModelUnavailableError,
    ParsingError,
    StorageError,
    TokenizationError,
    UnsupportedLanguageError,
    load_settings,
)
from codepack.adapters.tokens import TiktokenCounter
from codepack.domain.contracts import (
    DependencyEdge,
    EdgeKind,
    FileSkeleton,
    IndexHealth,
    PackedContext,
    ParsedFile,
    ParseDiagnostics,
    ResolutionStatus,
    SymbolChunk,
    SymbolKind,
    build_symbol_id,
    build_symbol_key,
    canonical_repo_path,
    normalize_repo_path,
)
from codepack.domain.parsing import AstBlockSpan, group_ast_subblocks
from codepack.domain.tokenization import FastTokenEstimator

SAMPLE_DIGEST = "b" * 64


def test_typed_error_hierarchy_carries_code_context_and_retryable() -> None:
    """Instantiate domain error subclasses with context -> expect stable metadata."""
    err = EncodingError("Bad UTF-16 payload", context={"file_path": "a.ps1"}, retryable=False)
    assert isinstance(err, ParsingError)
    assert isinstance(err, CodePackError)
    assert err.code == "encoding_error"
    assert err.context == {"file_path": "a.ps1"}
    assert err.retryable is False
    assert str(err) == "Bad UTF-16 payload"
    assert UnsupportedLanguageError("nope").code == "unsupported_language"
    assert LimitExceededError("cap").code == "limit_exceeded"
    assert StorageError("locked").retryable is True
    assert ModelUnavailableError("offline").retryable is True
    assert McpToolError("bad input").code == "mcp_tool_error"


@pytest.mark.parametrize(
    "overrides",
    [
        {"db_relative_path": "."},
        {"db_relative_path": "./"},
        {"db_relative_path": ".\\"},
        {"db_relative_path": ".codepack/"},
        {"db_relative_path": ".codepack/index.db\n"},
        {"token_encoding": "cl100k\x00base"},
        {"max_tokens": 256, "symbol_max_tokens": 400},
        {"max_tokens": 512, "skeleton_max_tokens": 1000},
    ],
)
def test_settings_reject_directory_db_paths_control_chars_and_budget_mismatch(
    overrides: dict[str, object],
) -> None:
    """Pass directory paths, control chars, and invalid token budgets -> ConfigurationError."""
    with pytest.raises(ConfigurationError):
        load_settings(overrides)


def test_normalize_path_applies_nfc_unicode_and_rejects_non_strings() -> None:
    """Normalize NFD accents to NFC and reject non-str inputs -> exact NFC path and ValueError."""
    nfd_path = unicodedata.normalize("NFD", "src/café.py")
    normalized = normalize_repo_path(nfd_path)
    assert unicodedata.is_normalized("NFC", normalized)
    assert canonical_repo_path("SRC/CafÉ.py") == "src/café.py"
    with pytest.raises(ValueError, match="Repository path must be a string"):
        normalize_repo_path(123)


@pytest.mark.parametrize("bad_occurrence", [1.5, "2", True, False, 0, -1])
def test_build_symbol_id_enforces_strict_positive_integer(bad_occurrence: object) -> None:
    """Pass floats, strings, bools, or <1 as occurrence -> expect ValueError."""
    with pytest.raises(ValueError, match="occurrence"):
        build_symbol_id("src/app.py", "run", occurrence=bad_occurrence)  # type: ignore[arg-type]


def test_build_symbol_key_is_distinct_across_signatures() -> None:
    """Compare symbol keys for two overloaded signatures -> expect distinct stable keys."""
    first_key = build_symbol_key("src/Calc.java", "Calc.add", SymbolKind.METHOD, "int add(int a)")
    second_key = build_symbol_key(
        "src/Calc.java", "Calc.add", SymbolKind.METHOD, "double add(double a)"
    )
    assert first_key != second_key
    assert first_key.startswith("src/Calc.java::Calc.add[method:")


def test_packed_context_and_health_enforce_consistency_invariants() -> None:
    """Reject PackedContext bad counts/dups and db_exists=False healthy -> ValidationError."""
    chunk = SymbolChunk(
        symbol_id="src/a.py::fn",
        file_path="src/a.py",
        language="python",
        kind=SymbolKind.FUNCTION,
        name="fn",
        qualified_name="fn",
        signature="def fn():",
        body="def fn(): pass",
        start_line=1,
        end_line=1,
        content_hash=SAMPLE_DIGEST,
        token_count=100,
    )
    with pytest.raises(ValidationError):
        PackedContext(
            query="find fn",
            symbols=(chunk,),
            total_tokens=10,
            max_tokens=500,
            naive_full_file_tokens=100,
        )
    with pytest.raises(ValidationError):
        PackedContext(
            query="dup fn",
            symbols=(chunk, chunk),
            total_tokens=200,
            max_tokens=500,
            naive_full_file_tokens=200,
        )
    with pytest.raises(ValidationError):
        IndexHealth(
            db_exists=False,
            is_healthy=True,
            total_files=0,
            total_symbols=0,
            embedded_symbols=0,
        )


def test_dependency_edge_and_parse_diagnostics_track_resolution_and_truncation() -> None:
    """Verify edge resolution status defaults and ParseDiagnostics partial state -> accurate."""
    edge = DependencyEdge(
        source_file="src/a.py",
        source_symbol="run",
        target_name="helper",
        target_file="src/helper.py",
        kind=EdgeKind.CALLS,
        line_number=5,
    )
    assert edge.resolution_status == ResolutionStatus.RESOLVED
    assert edge.confidence == 1.0
    diagnostics = ParseDiagnostics(edges_truncated=True, encoding_used="utf-16-le")
    skeleton = FileSkeleton(
        file_path="src/a.ps1",
        language="powershell",
        file_hash=SAMPLE_DIGEST,
        skeleton_text="function Run { ... }",
        token_count=5,
        line_count=1,
        indexed_at=datetime(2026, 12, 5, tzinfo=UTC),
    )
    parsed = ParsedFile(file_skeleton=skeleton, diagnostics=diagnostics)
    assert parsed.is_partial is True
    assert parsed.diagnostics.encoding_used == "utf-16-le"


def test_token_counters_and_chunking_reject_invalid_types() -> None:
    """Reject non-str and float args in token counters and AST chunk grouping -> ValueError."""
    with pytest.raises(TokenizationError):
        TiktokenCounter(None)  # type: ignore[arg-type]
    with pytest.raises(TokenizationError):
        TiktokenCounter(123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="max_tokens"):
        TiktokenCounter().truncate_to_tokens("def f(): pass", 2.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="max_tokens"):
        FastTokenEstimator().truncate_to_tokens("def f(): pass", 2.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="max_tokens"):
        group_ast_subblocks([AstBlockSpan(0, 10, 1, 1, 3)], 2.5)  # type: ignore[arg-type]
