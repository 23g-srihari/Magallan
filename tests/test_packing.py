"""Exhaustive unit tests for pure Step 6.1 token-budget context packing."""

import hashlib
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from magallan.adapters.tokens import TiktokenCounter
from magallan.domain.contracts import (
    CodeLocation,
    DependencyEdge,
    EdgeKind,
    FileSkeleton,
    FtsSkeletonHit,
    SearchHit,
    SymbolChunk,
    SymbolKind,
)
from magallan.domain.packing import (
    PackBudgetConfig,
    PackContextData,
    compute_non_overlapping_symbol_tokens,
    estimate_file_naive_tokens,
    pack_code_locations,
    pack_context,
    render_packed_context,
)

NOW = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
COUNTER = TiktokenCounter()


def _sha256_hex(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _make_symbol(
    file_path: str,
    name: str,
    body: str,
    start_line: int = 10,
    end_line: int = 25,
) -> SymbolChunk:
    short_name = name.rsplit(".", maxsplit=1)[-1]
    return SymbolChunk(
        symbol_id=f"{file_path}::{name}",
        symbol_key=f"{file_path}::{name}",
        file_path=file_path,
        language="python",
        kind=SymbolKind.FUNCTION,
        name=short_name,
        qualified_name=name,
        signature=f"def {short_name}():",
        docstring="Helper implementation.",
        body=body,
        start_line=start_line,
        end_line=end_line,
        content_hash=_sha256_hex(f"{file_path}-{name}-{start_line}"),
        token_count=COUNTER.count_tokens(body),
    )


def _make_skeleton(file_path: str, text: str, line_count: int = 100) -> FileSkeleton:
    return FileSkeleton(
        file_path=file_path,
        language="python",
        file_hash=_sha256_hex(f"file-{file_path}"),
        skeleton_text=text,
        token_count=COUNTER.count_tokens(text),
        line_count=line_count,
        indexed_at=NOW,
    )


def _make_hit(symbol: SymbolChunk, score: float = 0.9) -> SearchHit:
    return SearchHit(
        symbol=symbol,
        bm25_score=score,
        vector_score=score,
        rrf_score=score * 0.03,
        final_score=score,
    )


def _make_edge(
    source_file: str,
    source_symbol: str,
    target_name: str,
    line_number: int = 12,
    kind: EdgeKind = EdgeKind.CALLS,
) -> DependencyEdge:
    return DependencyEdge(
        source_file=source_file,
        source_symbol=source_symbol,
        target_name=target_name,
        kind=kind,
        line_number=line_number,
    )


def test_pack_budget_config_rejects_excess_reserve_and_invalid_bounds() -> None:
    """Reject reserve ratio sums above 0.80 and out-of-range budgets -> raise errors."""
    with pytest.raises(ValidationError):
        PackBudgetConfig(skeleton_reserve_ratio=0.60, edge_reserve_ratio=0.30)
    with pytest.raises(ValidationError):
        PackBudgetConfig(max_tokens=100)


def test_pack_context_empty_hits_returns_zero_budget_without_division_error() -> None:
    """Return empty PackedContext on zero hits with safe 0.0 savings ratio -> zero crash."""
    packed = pack_context("missing symbol", PackContextData(), token_counter=COUNTER)
    assert packed.symbols == ()
    assert packed.skeletons == ()
    assert packed.edges == ()
    assert packed.total_tokens == 0
    assert packed.naive_full_file_tokens == 0
    assert packed.token_savings_ratio == 0.0
    assert "_No matching code context found._" in render_packed_context(packed)


def test_pack_context_respects_budget_and_reclaims_unused_reserves() -> None:
    """Pack symbols, edges, and skeletons inside max_tokens with reserve reclamation."""
    sym_a = _make_symbol("src/a.py", "alpha", "def alpha():\n    return 1\n", 1, 5)
    sym_b = _make_symbol("src/b.py", "beta", "def beta():\n    return 2\n", 1, 5)
    skel_a = _make_skeleton("src/a.py", "def alpha(): ...", 40)
    edge_a = _make_edge("src/a.py", "alpha", "helper_fn", 3)
    bundle = PackContextData(
        search_hits=(_make_hit(sym_a, 0.95), _make_hit(sym_b, 0.80)),
        skeletons_by_path={"src/a.py": skel_a},
        edges_by_file={"src/a.py": (edge_a,)},
        full_file_tokens_by_path={"src/a.py": 800, "src/b.py": 600},
    )
    packed = pack_context(
        "alpha beta",
        bundle,
        config=PackBudgetConfig(max_tokens=400),
        token_counter=COUNTER,
    )
    assert len(packed.symbols) == 2
    assert packed.skeletons == (skel_a,)
    assert packed.edges == (edge_a,)
    assert packed.total_tokens <= 400
    assert COUNTER.count_tokens(render_packed_context(packed)) <= 400
    assert packed.token_savings_ratio > 0.70


def test_pack_context_deduplicates_ids_and_nested_class_method_spans() -> None:
    """Deduplicate identical symbol_ids and nested parent-child spans -> keep outer only."""
    outer = _make_symbol(
        "src/cls.py", "Service", "class Service:\n    def run(self): pass\n", 10, 50
    )
    inner = _make_symbol("src/cls.py", "Service.run", "def run(self): return 1\n", 20, 30)
    sibling = _make_symbol("src/cls.py", "standalone", "def standalone(): return 2\n", 60, 70)
    bundle = PackContextData(
        search_hits=(
            _make_hit(outer, 0.95),
            _make_hit(outer, 0.90),
            _make_hit(inner, 0.88),
            _make_hit(sibling, 0.85),
        )
    )
    packed = pack_context("Service", bundle, token_counter=COUNTER)
    packed_ids = [chunk.symbol_id for chunk in packed.symbols]
    assert packed_ids == ["src/cls.py::Service", "src/cls.py::standalone"]


def test_pack_context_keeps_narrow_child_first_and_distinct_file_lookalikes() -> None:
    """Avoid double-paying outer span after child, while keeping lookalikes across files."""
    child = _make_symbol("src/mod.py", "Box.open", "def open(self): return 1\n", 20, 30)
    outer = _make_symbol("src/mod.py", "Box", "class Box:\n    def open(self): pass\n", 10, 50)
    other = _make_symbol("src/other.py", "open", "def open(): return 2\n", 10, 20)
    bundle = PackContextData(
        search_hits=(_make_hit(child, 0.99), _make_hit(outer, 0.90), _make_hit(other, 0.85))
    )
    packed = pack_context("open", bundle, token_counter=COUNTER)
    assert [chunk.symbol_id for chunk in packed.symbols] == [
        "src/mod.py::Box.open",
        "src/other.py::open",
    ]


def test_pack_context_giant_subblocks_pack_only_matched_disjoint_parts() -> None:
    """Pack disjoint #part_1 and #part_2 sub-blocks without dragging unranked parts."""
    part1 = _make_symbol("src/big.py", "huge#part_1", "x = 1\n" * 4, 10, 30).model_copy(
        update={
            "symbol_id": "src/big.py::huge#part_1",
            "is_partial": True,
            "part_index": 1,
            "part_count": 3,
        }
    )
    part2 = _make_symbol("src/big.py", "huge#part_2", "y = 2\n" * 4, 31, 60).model_copy(
        update={
            "symbol_id": "src/big.py::huge#part_2",
            "is_partial": True,
            "part_index": 2,
            "part_count": 3,
        }
    )
    bundle = PackContextData(search_hits=(_make_hit(part1, 0.9), _make_hit(part2, 0.8)))
    packed = pack_context("huge", bundle, token_counter=COUNTER)
    assert len(packed.symbols) == 2


def test_pack_context_oversized_symbol_fallback_vs_strict_skip() -> None:
    """Truncate oversized #1 safely when fallback=True, or skip cleanly when fallback=False."""
    giant_body = "def giant_fn():\n" + ("    total += 1\n" * 160)
    giant = _make_symbol("src/g.py", "giant_fn", giant_body, 1, 170)
    small = _make_symbol("src/s.py", "tiny_fn", "def tiny_fn(): return 42\n", 1, 3)
    bundle_single = PackContextData(search_hits=(_make_hit(giant, 0.99),))

    packed_fallback = pack_context(
        "giant",
        bundle_single,
        config=PackBudgetConfig(max_tokens=256, allow_oversized_fallback=True),
        token_counter=COUNTER,
    )
    assert len(packed_fallback.symbols) == 1
    assert packed_fallback.symbols[0].is_partial is True
    assert "... [truncated]" in packed_fallback.symbols[0].body
    assert packed_fallback.total_tokens <= 256
    assert COUNTER.count_tokens(render_packed_context(packed_fallback)) <= 256

    bundle_pair = PackContextData(search_hits=(_make_hit(giant, 0.99), _make_hit(small, 0.80)))
    packed_strict = pack_context(
        "giant",
        bundle_pair,
        config=PackBudgetConfig(max_tokens=256, allow_oversized_fallback=False),
        token_counter=COUNTER,
    )
    assert [chunk.symbol_id for chunk in packed_strict.symbols] == ["src/s.py::tiny_fn"]
    assert packed_strict.total_tokens <= 256


def test_pack_context_handles_giant_skeleton_only_config_file() -> None:
    """Truncate oversized symbol-less FileSkeleton cleanly inside budget -> stay <= max_tokens."""
    big_yaml = "\n".join(f"service_{idx}: port_{8000 + idx}" for idx in range(180))
    yaml_skel = _make_skeleton("config/routes.yaml", big_yaml, 180).model_copy(
        update={"language": "yaml"}
    )
    bundle = PackContextData(
        skeletons_by_path={"config/routes.yaml": yaml_skel},
        skeleton_hits=(FtsSkeletonHit(file_skeleton=yaml_skel, bm25_score=9.5),),
    )
    packed = pack_context(
        "routes service",
        bundle,
        config=PackBudgetConfig(max_tokens=256),
        token_counter=COUNTER,
    )
    assert len(packed.skeletons) == 1
    assert "... [truncated]" in packed.skeletons[0].skeleton_text
    assert packed.total_tokens <= 256
    assert COUNTER.count_tokens(render_packed_context(packed)) <= 256


def test_pack_context_hub_edge_flooding_and_priority_ranking() -> None:
    """Cap hub edges strictly and prioritize edges touching packed symbols first."""
    sym = _make_symbol("src/hub.py", "target_fn", "def target_fn(): pass\n", 10, 12)
    unrelated = [_make_edge("src/hub.py", f"other_{i}", f"dep_{i}", 20 + i) for i in range(40)]
    direct = _make_edge("src/hub.py", "target_fn", "critical_call", 11)
    bundle = PackContextData(
        search_hits=(_make_hit(sym, 0.95),),
        edges_by_file={"src/hub.py": (*unrelated, direct, direct)},
    )
    packed = pack_context(
        "target_fn",
        bundle,
        config=PackBudgetConfig(max_tokens=600, max_edges=5),
        token_counter=COUNTER,
    )
    assert len(packed.edges) <= 5
    assert packed.edges[0].target_name == "critical_call"


def test_non_overlapping_naive_estimation_and_determinism() -> None:
    """Prevent double counting nested spans in naive baseline and assert deterministic output."""
    outer = _make_symbol("src/m.py", "Cls", "class Cls:\n    pass\n", 1, 50)
    inner = _make_symbol("src/m.py", "Cls.m", "def m(self): pass\n", 10, 20)
    skel = _make_skeleton("src/m.py", "class Cls: ...", 50)
    assert compute_non_overlapping_symbol_tokens([outer, inner]) == outer.token_count
    assert estimate_file_naive_tokens([outer, inner], skel) == outer.token_count + skel.token_count

    bundle = PackContextData(
        search_hits=(_make_hit(outer, 0.9),),
        skeletons_by_path={"src/m.py": skel},
    )
    first = render_packed_context(pack_context("Cls", bundle, token_counter=COUNTER))
    second = render_packed_context(pack_context("Cls", bundle, token_counter=COUNTER))
    assert first == second


def test_pack_code_locations_handles_empty_dedupe_minified_lines_and_overflow() -> None:
    """Enforce dedup, ultra-long line truncation, and omitted footer inside max_tokens."""
    empty_res = pack_code_locations("MISSING", (), max_tokens=256, token_counter=COUNTER)
    assert empty_res.included_count == 0
    assert empty_res.total_tokens <= 256

    minified = "x = " + ("alpha_beta_gamma + " * 300)
    locs = [
        CodeLocation(file_path="src/min.js", line_number=1, line_text=minified, score=9.0),
        CodeLocation(file_path="src/min.js", line_number=1, line_text="dup", score=8.0),
        *[
            CodeLocation(
                file_path=f"src/f_{i}.py",
                line_number=i + 2,
                line_text=f"TOKEN_VALUE = {i}",
                score=5.0,
            )
            for i in range(60)
        ],
    ]
    res = pack_code_locations("TOKEN_VALUE", locs, max_tokens=256, token_counter=COUNTER)
    assert res.total_tokens <= 256
    assert COUNTER.count_tokens(res.rendered_text) <= 256
    assert res.included_count >= 1
    assert res.omitted_count > 0
    assert "more locations omitted" in res.rendered_text
