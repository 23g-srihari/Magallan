"""Exhaustive unit and edge-case tests for immutable CodePack domain contracts."""

import math
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from codepack.domain.contracts import (
    DependencyEdge,
    EdgeKind,
    FileSkeleton,
    IndexHealth,
    PackedContext,
    SearchHit,
    SymbolChunk,
    SymbolKind,
    build_symbol_id,
    normalize_repo_path,
)

SAMPLE_DIGEST = "A" * 64
LOWER_SAMPLE_DIGEST = "a" * 64


def _make_symbol_chunk(
    file_path: str = "src/codepack/auth.py",
    start_line: int = 10,
    end_line: int = 25,
    token_count: int = 42,
) -> SymbolChunk:
    return SymbolChunk(
        symbol_id=build_symbol_id(file_path, "AuthService.login"),
        file_path=file_path,
        language="Python",
        kind=SymbolKind.METHOD,
        name="login",
        qualified_name="AuthService.login",
        signature="def login(self, username: str) -> bool:",
        docstring="Authenticate a user.",
        body="def login(self, username: str) -> bool:\n    return bool(username)",
        start_line=start_line,
        end_line=end_line,
        content_hash=SAMPLE_DIGEST,
        token_count=token_count,
    )


def _make_file_skeleton(
    file_path: str = "src/codepack/auth.py",
    skeleton_text: str = "class AuthService:\n    def login(self, username: str) -> bool: ...",
    line_count: int = 25,
    token_count: int = 18,
) -> FileSkeleton:
    return FileSkeleton(
        file_path=file_path,
        language="PYTHON",
        file_hash=SAMPLE_DIGEST,
        skeleton_text=skeleton_text,
        token_count=token_count,
        line_count=line_count,
        indexed_at=datetime(2026, 12, 3, 12, 0, tzinfo=UTC),
    )


@pytest.mark.parametrize(
    ("raw_path", "expected_path"),
    [
        ("src/app.py", "src/app.py"),
        ("src\\codepack\\config.py", "src/codepack/config.py"),
        ("./src//nested/./main.py", "src/nested/main.py"),
        (".\\src\\nested\\main.py", "src/nested/main.py"),
        (".gitignore", ".gitignore"),
        (".github/workflows/ci.yml", ".github/workflows/ci.yml"),
    ],
)
def test_normalize_repo_path_accepts_valid_relative_paths(
    raw_path: str,
    expected_path: str,
) -> None:
    assert normalize_repo_path(raw_path) == expected_path


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "",
        "   ",
        ".",
        "./",
        "./.",
        "src/",
        "src\\",
        "/etc/passwd",
        "//server/share/file.py",
        "\\Windows\\System32\\file.py",
        "C:\\repo\\file.py",
        "D:file.py",
        "../secret.py",
        "src/../../secret.py",
        "src/bad\x00name.py",
    ],
)
def test_normalize_repo_path_rejects_unsafe_or_empty_paths(unsafe_path: str) -> None:
    with pytest.raises(ValueError, match="Repository path"):
        normalize_repo_path(unsafe_path)


def test_build_symbol_id_is_line_shift_immune_and_handles_overloads() -> None:
    first_id = build_symbol_id("src\\auth.py", "AuthService.login")
    second_id = build_symbol_id("src/auth.py", "AuthService.login", occurrence=2)
    assert first_id == "src/auth.py::AuthService.login"
    assert second_id == "src/auth.py::AuthService.login#2"
    with pytest.raises(ValueError, match="occurrence"):
        build_symbol_id("src/auth.py", "AuthService.login", occurrence=0)
    with pytest.raises(ValueError, match="occurrence"):
        build_symbol_id("src/auth.py", "AuthService.login", occurrence=True)


def test_symbol_chunk_normalizes_language_hash_and_forbids_mutation() -> None:
    chunk = _make_symbol_chunk(file_path="src\\codepack\\auth.py")
    assert chunk.file_path == "src/codepack/auth.py"
    assert chunk.language == "python"
    assert chunk.content_hash == LOWER_SAMPLE_DIGEST
    with pytest.raises(ValidationError):
        chunk.token_count = 99
    with pytest.raises(ValidationError):
        SymbolChunk(
            symbol_id="a.py::fn",
            file_path="a.py",
            language="python",
            kind=SymbolKind.FUNCTION,
            name="fn",
            qualified_name="fn",
            signature="def fn():",
            body="def fn(): pass",
            start_line=1,
            end_line=1,
            content_hash=SAMPLE_DIGEST,
            token_count=3,
            unexpected_extra="nope",  # type: ignore[call-arg]
        )


@pytest.mark.parametrize(
    ("start_line", "end_line"),
    [(0, 5), (-1, 5), (10, 9), (True, 5)],
)
def test_symbol_chunk_rejects_invalid_line_spans(start_line: int, end_line: int) -> None:
    with pytest.raises(ValidationError):
        _make_symbol_chunk(start_line=start_line, end_line=end_line)


@pytest.mark.parametrize("bad_digest", ["", "abc", "g" * 64, "a" * 63, "a" * 65])
def test_contracts_reject_invalid_sha256_digests(bad_digest: str) -> None:
    with pytest.raises(ValidationError):
        FileSkeleton(
            file_path="empty.py",
            language="python",
            file_hash=bad_digest,
            skeleton_text="",
            token_count=0,
            line_count=0,
            indexed_at=datetime(2026, 12, 3, tzinfo=UTC),
        )


def test_empty_file_skeleton_allows_zero_lines_and_normalizes_timezone_to_utc() -> None:
    ist_offset = timezone(timedelta(hours=5, minutes=30))
    skeleton = FileSkeleton(
        file_path="src\\pkg\\__init__.py",
        language="Python",
        file_hash=SAMPLE_DIGEST,
        skeleton_text="",
        token_count=0,
        line_count=0,
        indexed_at=datetime(2026, 12, 3, 18, 30, tzinfo=ist_offset),
    )
    assert skeleton.file_path == "src/pkg/__init__.py"
    assert skeleton.line_count == 0
    assert skeleton.indexed_at.tzinfo is UTC
    assert skeleton.indexed_at.hour == 13


def test_file_skeleton_and_health_reject_naive_datetimes() -> None:
    naive_time = datetime(2026, 12, 3, 12, 0, tzinfo=UTC).replace(tzinfo=None)
    with pytest.raises(ValidationError):
        FileSkeleton(
            file_path="a.py",
            language="python",
            file_hash=SAMPLE_DIGEST,
            skeleton_text="",
            token_count=0,
            line_count=0,
            indexed_at=naive_time,
        )
    with pytest.raises(ValidationError):
        IndexHealth(
            db_exists=True,
            is_healthy=True,
            total_files=1,
            total_symbols=1,
            embedded_symbols=1,
            last_synced_at=naive_time,
        )


def test_dependency_edge_allows_external_target_and_validates_internal_target() -> None:
    external_edge = DependencyEdge(
        source_file="src\\api.py",
        source_symbol="<module>",
        target_name="fastapi.HTTPException",
        target_file=None,
        kind=EdgeKind.IMPORTS,
        line_number=1,
    )
    internal_edge = DependencyEdge(
        source_file="src/api.py",
        source_symbol="handle",
        target_name="verify_token",
        target_file=".\\src\\auth.py",
        kind=EdgeKind.CALLS,
        line_number=14,
    )
    assert external_edge.source_file == "src/api.py"
    assert external_edge.target_file is None
    assert internal_edge.target_file == "src/auth.py"
    with pytest.raises(ValidationError):
        DependencyEdge(
            source_file="src/api.py",
            source_symbol="handle",
            target_name="evil",
            target_file="../outside.py",
            kind=EdgeKind.IMPORTS,
            line_number=1,
        )


@pytest.mark.parametrize(
    "bad_score",
    [math.nan, math.inf, -math.inf, True, False],
)
def test_search_hit_rejects_non_finite_or_boolean_scores(bad_score: float) -> None:
    symbol = _make_symbol_chunk()
    with pytest.raises(ValidationError):
        SearchHit(
            symbol=symbol,
            bm25_score=bad_score,
            vector_score=0.8,
            rrf_score=0.03,
            final_score=0.9,
        )
    with pytest.raises(ValidationError):
        SearchHit(
            symbol=symbol,
            bm25_score=1.2,
            vector_score=0.8,
            rrf_score=0.03,
            rerank_score=bad_score,
            final_score=0.9,
        )


def test_packed_context_enforces_token_budget_and_calculates_savings() -> None:
    symbol = _make_symbol_chunk(token_count=400)
    skeleton = _make_file_skeleton(token_count=100)
    packed = PackedContext(
        query="where is user login handled",
        symbols=(symbol,),
        skeletons=(skeleton,),
        edges=(),
        total_tokens=500,
        max_tokens=3000,
        naive_full_file_tokens=5000,
    )
    assert packed.token_savings_ratio == pytest.approx(0.9)

    zero_naive = PackedContext(
        query="empty repo",
        total_tokens=0,
        max_tokens=3000,
        naive_full_file_tokens=0,
    )
    assert zero_naive.token_savings_ratio == 0.0

    with pytest.raises(ValidationError):
        PackedContext(
            query="overflow",
            symbols=(symbol,),
            total_tokens=3001,
            max_tokens=3000,
            naive_full_file_tokens=5000,
        )


def test_index_health_forbids_embedded_exceeding_total_symbols() -> None:
    healthy = IndexHealth(
        db_exists=True,
        is_healthy=True,
        total_files=10,
        total_symbols=100,
        embedded_symbols=80,
        last_synced_at=datetime(2026, 12, 3, tzinfo=UTC),
    )
    assert healthy.embedded_symbols == 80
    with pytest.raises(ValidationError):
        IndexHealth(
            db_exists=True,
            is_healthy=True,
            total_files=10,
            total_symbols=100,
            embedded_symbols=101,
        )
