"""Integration tests for ContextPackService with real Tree-sitter, SQLite, and Tiktoken."""

from datetime import UTC, datetime
from pathlib import Path

from magallan.adapters.parsing.tree_sitter_parser import TreeSitterCodeParser
from magallan.adapters.storage import SqliteIndexStore, SqliteVectorIndex
from magallan.adapters.tokens import TiktokenCounter
from magallan.app import ContextPackService, HybridSearchService
from magallan.config import load_settings
from magallan.domain.packing import PackBudgetConfig

NOW = datetime(2026, 12, 12, 12, 30, 0, tzinfo=UTC)


def _seed_sample_repo(store: SqliteIndexStore) -> None:
    parser = TreeSitterCodeParser()
    filler_helpers = "\n".join(
        f"def unrelated_helper_{idx}(value: int) -> int:\n"
        f'    """Auxiliary arithmetic helper number {idx}."""\n'
        f"    accumulator = value + {idx}\n"
        f"    return accumulator * 2\n"
        for idx in range(25)
    )
    files = {
        "src/billing/invoice.py": (
            "from src.billing.tax import calculate_vat\n\n"
            "def generate_invoice_total(amount: float) -> float:\n"
            '    """Compute net total plus VAT rate."""\n'
            "    tax_part = calculate_vat(amount)\n"
            "    return round(amount + tax_part, 2)\n\n" + filler_helpers
        ),
        "src/billing/tax.py": (
            "DEFAULT_VAT_RATE = 0.18\n\n"
            "def calculate_vat(subtotal: float) -> float:\n"
            '    """Compute value-added tax using DEFAULT_VAT_RATE."""\n'
            "    return subtotal * DEFAULT_VAT_RATE\n"
        ),
        "docs/runbook.md": (
            "Gateway runbook note.\n\n"
            "If gateway_timeout_fallback triggers, verify gateway_backoff_policy and retry queue.\n"
        ),
    }
    for rel_path, content in files.items():
        parsed = parser.parse_file(rel_path, content.encode("utf-8"), NOW)
        store.upsert_parsed_file(parsed)


def test_context_pack_service_packs_symbols_edges_and_skeletons(tmp_path: Path) -> None:
    """Pack matched functions, edges, and collapsed skeletons from real SQLite store."""
    settings = load_settings()
    counter = TiktokenCounter(settings.token_encoding)
    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec,
    ):
        _seed_sample_repo(store)
        search_svc = HybridSearchService(store, vec, settings=settings)
        pack_svc = ContextPackService(store, search_svc, counter, settings)
        result = pack_svc.pack_prompt(
            "generate_invoice_total",
            config=PackBudgetConfig(max_tokens=700),
            use_semantic=False,
        )
    assert result.packed.total_tokens <= 700
    assert counter.count_tokens(result.rendered_text) <= 700
    assert any(sym.name == "generate_invoice_total" for sym in result.packed.symbols)
    assert any(skel.file_path == "src/billing/invoice.py" for skel in result.packed.skeletons)
    assert result.packed.naive_full_file_tokens > result.packed.total_tokens
    assert result.packed.token_savings_ratio > 0.25


def test_context_pack_service_skeleton_fallback_for_symbolless_doc(tmp_path: Path) -> None:
    """Fall back to skeleton FTS hits when query targets symbol-less markdown prose."""
    settings = load_settings()
    counter = TiktokenCounter(settings.token_encoding)
    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec,
    ):
        _seed_sample_repo(store)
        assert store.get_file_symbols("docs/runbook.md") == ()
        search_svc = HybridSearchService(store, vec, settings=settings)
        pack_svc = ContextPackService(store, search_svc, counter, settings)
        packed = pack_svc.pack(
            "gateway_timeout_fallback gateway_backoff_policy", use_semantic=False
        )
    assert packed.symbols == ()
    assert any(skel.file_path == "docs/runbook.md" for skel in packed.skeletons)
    assert packed.total_tokens <= settings.max_tokens


def test_context_pack_service_pack_locations_respects_budget(tmp_path: Path) -> None:
    """Pack exact find_code_locations matches cleanly within tight 256-token cap."""
    settings = load_settings()
    counter = TiktokenCounter(settings.token_encoding)
    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store,
        SqliteVectorIndex(tmp_path, settings=settings) as vec,
    ):
        _seed_sample_repo(store)
        search_svc = HybridSearchService(store, vec, settings=settings)
        pack_svc = ContextPackService(store, search_svc, counter, settings)
        loc_res = pack_svc.pack_locations("DEFAULT_VAT_RATE", max_tokens=256)
    assert loc_res.included_count >= 1
    assert loc_res.total_tokens <= 256
    assert "src/billing/tax.py" in loc_res.rendered_text
