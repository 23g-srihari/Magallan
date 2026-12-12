"""Unit tests for Step 6.2 Zoom 3, 4, 5, and 8 pure builders and git hunk parser."""

import hashlib
from datetime import UTC, datetime

from magallan.adapters.git import parse_unified_diff_hunks
from magallan.adapters.tokens import TiktokenCounter
from magallan.domain.contracts import (
    DependencyEdge,
    EdgeKind,
    FileSkeleton,
    ResolutionStatus,
    SymbolChunk,
    SymbolKind,
)
from magallan.domain.zoom import (
    ChangeStatus,
    ChangesZoomBundle,
    GitChangesSnapshot,
    GitFileChange,
    GraphZoomBundle,
    ZoomDirection,
    build_changes_zoom,
    build_graph_zoom,
    build_skeleton_zoom,
    build_symbol_zoom,
)

NOW = datetime(2026, 12, 12, 14, 0, 0, tzinfo=UTC)
COUNTER = TiktokenCounter()


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _sym(
    file_path: str,
    name: str,
    body: str,
    start: int = 10,
    end: int = 20,
) -> SymbolChunk:
    return SymbolChunk(
        symbol_id=f"{file_path}::{name}",
        symbol_key=f"{file_path}::{name}",
        file_path=file_path,
        language="python",
        kind=SymbolKind.FUNCTION,
        name=name.rsplit(".", maxsplit=1)[-1],
        qualified_name=name,
        signature=f"def {name}():",
        docstring="",
        body=body,
        start_line=start,
        end_line=end,
        content_hash=_sha(f"{file_path}:{name}:{start}"),
        token_count=COUNTER.count_tokens(body),
    )


def _edge(
    src_file: str,
    src_sym: str,
    dst_name: str,
    *,
    dst_file: str | None = None,
    kind: EdgeKind = EdgeKind.CALLS,
    line: int = 12,
) -> DependencyEdge:
    status = ResolutionStatus.RESOLVED if dst_file is not None else ResolutionStatus.UNRESOLVED
    return DependencyEdge(
        source_file=src_file,
        source_symbol=src_sym,
        target_name=dst_name,
        target_file=dst_file,
        kind=kind,
        line_number=line,
        resolution_status=status,
    )


def test_skeleton_missing_oversized_and_hub_edge_capping() -> None:
    """Truncate giant skeletons cleanly, cap hub edges, and handle missing paths -> pass."""
    missing = build_skeleton_zoom("missing.py", None, max_tokens=256, token_counter=COUNTER)
    assert missing.found is False
    assert "not found in the index" in missing.rendered_text

    giant_text = "\n".join(f"def stub_{idx}(arg: int) -> int: ..." for idx in range(250))
    giant_skel = FileSkeleton(
        file_path="src/huge.py",
        language="python",
        file_hash=_sha("huge"),
        skeleton_text=giant_text,
        token_count=COUNTER.count_tokens(giant_text),
        line_count=250,
        indexed_at=NOW,
    )
    giant_res = build_skeleton_zoom(
        "src/huge.py", giant_skel, max_tokens=256, token_counter=COUNTER
    )
    assert giant_res.found is True
    assert giant_res.total_tokens <= 256
    assert COUNTER.count_tokens(giant_res.rendered_text) <= 256
    assert "... [truncated]" in giant_res.rendered_text

    small_skel = giant_skel.model_copy(
        update={"skeleton_text": "def ok(): ...", "token_count": 5, "line_count": 2}
    )
    many_edges = [_edge("src/huge.py", "ok", f"dep_{i}", line=i + 1) for i in range(60)]
    capped_res = build_skeleton_zoom(
        "src/huge.py", small_skel, many_edges, max_tokens=256, token_counter=COUNTER
    )
    assert capped_res.total_tokens <= 256
    assert capped_res.omitted_count > 0


def test_graph_zoom_separates_covering_tests_inheritance_and_unknown() -> None:
    """Separate covering tests from prod callers, surface inheritance, and handle unknown."""
    empty = build_graph_zoom(
        GraphZoomBundle(target="unknown_sym"), max_tokens=256, token_counter=COUNTER
    )
    assert empty.found is False

    bundle = GraphZoomBundle(
        target="IndexStore",
        resolved_file="src/ports/storage.py",
        incoming_edges=(
            _edge("src/app/service.py", "run", "IndexStore", dst_file="src/ports/storage.py"),
            _edge(
                "tests/test_store.py", "test_crud", "IndexStore", dst_file="src/ports/storage.py"
            ),
        ),
        inheritance_edges=(
            _edge(
                "src/adapters/sqlite.py",
                "SqliteIndexStore",
                "IndexStore",
                dst_file="src/ports/storage.py",
                kind=EdgeKind.IMPLEMENTS,
            ),
        ),
        outgoing_edges=(
            _edge("src/ports/storage.py", "IndexStore", "ParsedFile", kind=EdgeKind.IMPORTS),
        ),
    )
    res = build_graph_zoom(
        bundle, direction=ZoomDirection.BOTH, max_tokens=700, token_counter=COUNTER
    )
    assert res.found is True
    assert "Covering Tests" in res.rendered_text
    assert "tests/test_store.py" in res.rendered_text
    assert "Implementations & Inheritance" in res.rendered_text
    assert "SqliteIndexStore" in res.rendered_text
    assert "Incoming Callers" in res.rendered_text
    assert "Outgoing Calls & Imports" in res.rendered_text
    assert res.total_tokens <= 700


def test_symbol_zoom_precedence_ambiguity_multipart_and_oversized() -> None:
    """Test Zoom 5 precedence, alternative list, multi-part reassembly, giant cutoff, and miss."""
    missing = build_symbol_zoom("no_such", (), max_tokens=256, token_counter=COUNTER)
    assert missing.found is False

    test_run = _sym("tests/test_x.py", "run", "def run(): pass\n", start=1, end=3)
    prod_run = _sym("src/core.py", "Service.run", "def run(self): return 1\n", start=10, end=12)
    other_run = _sym("src/cli.py", "run", "def run(): return 2\n", start=5, end=7)
    ambig = build_symbol_zoom(
        "run", (test_run, prod_run, other_run), max_tokens=512, token_counter=COUNTER
    )
    assert ambig.found is True
    assert "src/core.py" in ambig.rendered_text
    assert "Other Matching Symbols" in ambig.rendered_text

    part2 = _sym("src/big.py", "huge#part_2", "step_two()\n", start=30, end=50).model_copy(
        update={"is_partial": True, "part_index": 2, "part_count": 2}
    )
    part1 = _sym("src/big.py", "huge#part_1", "step_one()\n", start=10, end=29).model_copy(
        update={"is_partial": True, "part_index": 1, "part_count": 2}
    )
    multi = build_symbol_zoom(
        "huge", (), part_chunks=(part2, part1), max_tokens=512, token_counter=COUNTER
    )
    assert multi.found is True
    assert multi.rendered_text.index("step_one()") < multi.rendered_text.index("step_two()")

    giant_fn = _sym("src/g.py", "massive", "x = 1\n" * 200, start=1, end=201)
    capped = build_symbol_zoom("massive", (giant_fn,), max_tokens=256, token_counter=COUNTER)
    assert capped.total_tokens <= 256
    assert "... [truncated]" in capped.rendered_text


def test_changes_zoom_handles_non_git_clean_and_hunk_mapping() -> None:
    """Verify non-git fallback, clean tree, touched symbol linking, and lockfile/binary safety."""
    non_git = build_changes_zoom(
        ChangesZoomBundle(snapshot=GitChangesSnapshot(is_git_repo=False)),
        max_tokens=256,
        token_counter=COUNTER,
    )
    assert non_git.found is False

    clean = build_changes_zoom(
        ChangesZoomBundle(snapshot=GitChangesSnapshot(is_git_repo=True, changes=())),
        max_tokens=256,
        token_counter=COUNTER,
    )
    assert clean.found is True
    assert "Working tree is clean" in clean.rendered_text

    edited_sym = _sym("src/auth.py", "verify_token", "def verify_token(): return True\n", 40, 55)
    snapshot = GitChangesSnapshot(
        is_git_repo=True,
        scope_label="working-tree",
        changes=(
            GitFileChange(
                file_path="src/auth.py",
                status=ChangeStatus.MODIFIED,
                changed_line_spans=((42, 44),),
            ),
            GitFileChange(
                file_path="package-lock.json",
                status=ChangeStatus.MODIFIED,
                changed_line_spans=((1, 15000),),
            ),
            GitFileChange(
                file_path="assets/logo.png", status=ChangeStatus.MODIFIED, is_binary=True
            ),
            GitFileChange(
                file_path="src/new_name.py",
                previous_path="src/old_name.py",
                status=ChangeStatus.RENAMED,
            ),
            GitFileChange(file_path="src/removed.py", status=ChangeStatus.DELETED),
        ),
    )
    bundle = ChangesZoomBundle(
        snapshot=snapshot,
        touched_symbols_by_file={"src/auth.py": (edited_sym,)},
        impact_edges=(
            _edge("tests/test_auth.py", "test_verify", "verify_token", dst_file="src/auth.py"),
        ),
    )
    res = build_changes_zoom(bundle, max_tokens=600, token_counter=COUNTER)
    assert res.found is True
    assert res.total_tokens <= 600
    assert "verify_token" in res.rendered_text
    assert "tests/test_auth.py" in res.rendered_text
    assert "binary" in res.rendered_text
    assert "src/old_name.py" in res.rendered_text


def test_parse_unified_diff_hunks_extracts_line_spans_and_binary() -> None:
    """Parse @@ hunk headers and binary diff markers without retaining raw diff lines."""
    sample_diff = (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -10 +12,3 @@ def foo():\n"
        "+line1\n+line2\n+line3\n"
        "diff --git a/assets/icon.png b/assets/icon.png\n"
        "Binary files a/assets/icon.png and b/assets/icon.png differ\n"
    )
    spans, binaries = parse_unified_diff_hunks(sample_diff)
    assert spans["src/app.py"] == [(12, 14)]
    assert binaries == {"assets/icon.png"}
