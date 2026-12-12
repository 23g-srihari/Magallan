"""Unit and SQLite boundary tests for Step 6.2 Zoom 1 and Zoom 2 overviews."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from magallan.adapters.storage import SqliteIndexStore, SqliteZoomReader
from magallan.adapters.tokens import TiktokenCounter
from magallan.config import load_settings
from magallan.domain.contracts import (
    DependencyEdge,
    EdgeKind,
    FileSkeleton,
    ParsedFile,
    ResolutionStatus,
    SymbolChunk,
    SymbolKind,
)
from magallan.domain.zoom import (
    FolderStat,
    FolderSummaryInput,
    HubTargetStat,
    LanguageStat,
    OverviewSummaryInput,
    build_folder_overview,
    build_repo_overview,
)

NOW = datetime(2026, 12, 12, 14, 0, 0, tzinfo=UTC)
COUNTER = TiktokenCounter()


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _make_symbol(
    file_path: str,
    name: str,
    sig: str,
    *,
    doc: str = "",
    kind: SymbolKind = SymbolKind.FUNCTION,
    line: int = 10,
) -> SymbolChunk:
    body = f"{sig}\n    pass\n"
    return SymbolChunk(
        symbol_id=f"{file_path}::{name}",
        symbol_key=f"{file_path}::{name}",
        file_path=file_path,
        language="python",
        kind=kind,
        name=name.rsplit(".", maxsplit=1)[-1],
        qualified_name=name,
        signature=sig,
        docstring=doc,
        body=body,
        start_line=line,
        end_line=line + 2,
        content_hash=_sha(f"{file_path}:{name}"),
        token_count=COUNTER.count_tokens(body),
    )


def _make_skeleton(
    file_path: str, text: str, lang: str = "python", lines: int = 20
) -> FileSkeleton:
    return FileSkeleton(
        file_path=file_path,
        language=lang,
        file_hash=_sha(file_path),
        skeleton_text=text,
        token_count=COUNTER.count_tokens(text),
        line_count=lines,
        indexed_at=NOW,
    )


def test_repo_overview_empty_index() -> None:
    """Return found=False and safe 0-division-free summary on empty index -> no crash."""
    res = build_repo_overview(OverviewSummaryInput(), max_tokens=256, token_counter=COUNTER)
    assert res.found is False
    assert res.zoom_level == 1
    assert "No indexed files found" in res.rendered_text
    assert res.total_tokens <= 256


def test_repo_overview_caps_giant_readme_and_manifests() -> None:
    """Cap giant 50k-line README excerpt cleanly so folders and hubs fit inside max_tokens."""
    huge_readme = "\n".join(f"Section line {idx} explaining project details." for idx in range(400))
    summary = OverviewSummaryInput(
        total_files=120,
        total_symbols=900,
        total_lines=15000,
        language_stats=(LanguageStat(language="python", file_count=120, line_count=15000),),
        doc_excerpts=(_make_skeleton("README.md", huge_readme, lang="markdown", lines=400),),
        hub_files=(
            HubTargetStat(
                file_path="src/engine.py",
                incoming_edge_count=45,
                symbols=(_make_symbol("src/engine.py", "BillingEngine", "class BillingEngine:"),),
            ),
        ),
        folder_stats=(
            FolderStat(folder_path="src/", file_count=100, symbol_count=800, line_count=12000),
        ),
        total_folder_count=1,
    )
    res = build_repo_overview(summary, max_tokens=600, token_counter=COUNTER)
    assert res.found is True
    assert res.total_tokens <= 600
    assert COUNTER.count_tokens(res.rendered_text) <= 600
    assert "... [truncated]" in res.rendered_text
    assert "src/" in res.rendered_text


def test_repo_overview_without_markdown_or_docstrings() -> None:
    """Skip doc summary gracefully on 0-.md repos and surface hubs and entrypoints instead."""
    hub_sym = _make_symbol(
        "src/a/f1.py", "OrderLedger", "class OrderLedger:", kind=SymbolKind.CLASS
    )
    entry_sym = _make_symbol("src/b/x2.py", "main", "def main(argv: list[str]) -> int:")
    summary = OverviewSummaryInput(
        total_files=20,
        total_symbols=80,
        total_lines=1400,
        language_stats=(LanguageStat(language="python", file_count=20, line_count=1400),),
        doc_excerpts=(),
        hub_files=(
            HubTargetStat(file_path="src/a/f1.py", incoming_edge_count=18, symbols=(hub_sym,)),
        ),
        entrypoints=(entry_sym,),
        folder_stats=(
            FolderStat(
                folder_path="src/",
                file_count=20,
                symbol_count=80,
                line_count=1400,
                languages=("python",),
                highlights=(hub_sym,),
            ),
        ),
        total_folder_count=1,
    )
    res = build_repo_overview(summary, max_tokens=600, token_counter=COUNTER)
    assert res.found is True
    assert "Project Summary" not in res.rendered_text
    assert "OrderLedger" in res.rendered_text
    assert "def main" in res.rendered_text
    assert res.total_tokens <= 600


def test_repo_overview_standalone_files_and_root_only_grouping(tmp_path: Path) -> None:
    """Group root files under (root) and fall back to signatures when zero edges exist."""
    settings = load_settings()
    with SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store:
        store.bootstrap()
        sig = "def parse_records(raw_rows: list[str]) -> int:"
        sym = _make_symbol("app.py", "parse_records", sig, doc="")
        parsed = ParsedFile(
            file_skeleton=_make_skeleton("app.py", f"{sig} ...", lines=12),
            symbols=(sym,),
            edges=(),
        )
        store.upsert_parsed_file(parsed)
    with SqliteZoomReader(tmp_path, settings=settings) as reader:
        overview_data = reader.fetch_repo_overview_data()
    res = build_repo_overview(overview_data, max_tokens=512, token_counter=COUNTER)
    assert res.found is True
    assert "(root)" in res.rendered_text
    assert "parse_records" in res.rendered_text


def test_repo_overview_collapses_excess_folders_within_budget() -> None:
    """Collapse 60+ folders cleanly inside tight max_tokens budget with omitted counter."""
    many_folders = tuple(
        FolderStat(
            folder_path=f"pkg_{idx:02d}/",
            file_count=100 - idx,
            symbol_count=500,
            line_count=4000,
            languages=("python",),
        )
        for idx in range(50)
    )
    summary = OverviewSummaryInput(
        total_files=3000,
        total_symbols=25000,
        total_lines=200000,
        language_stats=(LanguageStat(language="python", file_count=3000, line_count=200000),),
        folder_stats=many_folders,
        total_folder_count=80,
    )
    res = build_repo_overview(summary, max_tokens=300, token_counter=COUNTER)
    assert res.total_tokens <= 300
    assert COUNTER.count_tokens(res.rendered_text) <= 300
    assert res.omitted_count > 30


def test_folder_overview_avoids_prefix_bleed_and_normalizes_paths(tmp_path: Path) -> None:
    """Match src/billing strictly without bleeding into sibling src/billing_v2."""
    settings = load_settings()
    with SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store:
        store.bootstrap()
        bill_sym = _make_symbol("src/billing/core.py", "charge", "def charge(amt: int):")
        v2_sym = _make_symbol("src/billing_v2/core.py", "charge_v2", "def charge_v2(amt: int):")
        edge = DependencyEdge(
            source_file="src/api/routes.py",
            source_symbol="pay",
            target_name="charge",
            target_file="src/billing/core.py",
            kind=EdgeKind.CALLS,
            line_number=8,
            resolution_status=ResolutionStatus.RESOLVED,
        )
        store.upsert_parsed_file(
            ParsedFile(
                file_skeleton=_make_skeleton("src/billing/core.py", "def charge(amt: int): ..."),
                symbols=(bill_sym,),
                edges=(),
            )
        )
        store.upsert_parsed_file(
            ParsedFile(
                file_skeleton=_make_skeleton(
                    "src/billing_v2/core.py", "def charge_v2(amt: int): ..."
                ),
                symbols=(v2_sym,),
                edges=(),
            )
        )
        store.upsert_parsed_file(
            ParsedFile(
                file_skeleton=_make_skeleton("src/api/routes.py", "def pay(): ..."),
                symbols=(_make_symbol("src/api/routes.py", "pay", "def pay():"),),
                edges=(edge,),
            )
        )
    with SqliteZoomReader(tmp_path, settings=settings) as reader:
        folder_data = reader.fetch_folder_overview_data(r"src\billing\\")
    res = build_folder_overview(folder_data, max_tokens=700, token_counter=COUNTER)
    assert res.found is True
    assert res.target == "src/billing"
    assert "charge" in res.rendered_text
    assert "billing_v2" not in res.rendered_text
    assert "src/api/routes.py" in res.rendered_text


def test_folder_overview_missing_and_symbolless_docs_folder() -> None:
    """Handle missing path with found=False and symbol-less docs folders cleanly."""
    missing = build_folder_overview(
        FolderSummaryInput(folder_path="no/such/dir"), max_tokens=256, token_counter=COUNTER
    )
    assert missing.found is False
    assert "No indexed files found" in missing.rendered_text

    docs_only = FolderSummaryInput(
        folder_path="docs",
        file_count=2,
        symbol_count=0,
        line_count=90,
        language_stats=(LanguageStat(language="markdown", file_count=2, line_count=90),),
        file_skeletons=(_make_skeleton("docs/runbook.md", "Runbook", lang="markdown", lines=50),),
        key_symbols=(),
    )
    docs_res = build_folder_overview(docs_only, max_tokens=400, token_counter=COUNTER)
    assert docs_res.found is True
    assert "docs/runbook.md" in docs_res.rendered_text
    assert "No parsed functions or classes" in docs_res.rendered_text
