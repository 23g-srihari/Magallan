"""End-to-end integration tests for ContextZoomService across SQLite, Tree-sitter, and Git."""

import hashlib
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from magallan.adapters.git import SubprocessGitInspector
from magallan.adapters.parsing.tree_sitter_parser import TreeSitterCodeParser
from magallan.adapters.storage import SqliteIndexStore, SqliteZoomReader
from magallan.adapters.tokens import TiktokenCounter
from magallan.app import ContextZoomService
from magallan.config import load_settings
from magallan.domain.contracts import FileSkeleton, ParsedFile, SymbolChunk, SymbolKind
from magallan.domain.zoom import ZoomDirection

NOW = datetime(2026, 12, 12, 14, 15, 0, tzinfo=UTC)


def _seed_zoom_repo(workspace: Path) -> None:
    files = {
        "src/ports.py": (
            "from typing import Protocol\n\n"
            "class PaymentGateway(Protocol):\n"
            '    """Gateway contract for charging cards."""\n'
            "    def charge(self, amount: int) -> bool: ...\n"
        ),
        "src/stripe_impl.py": (
            "from src.ports import PaymentGateway\n\n"
            "class StripeGateway(PaymentGateway):\n"
            '    """Stripe implementation of PaymentGateway."""\n'
            "    def charge(self, amount: int) -> bool:\n"
            "        return verify_amount(amount)\n\n"
            "def verify_amount(amount: int) -> bool:\n"
            "    return amount > 0 and cycle_a(amount)\n\n"
            "def cycle_a(val_num: int) -> bool:\n"
            "    return cycle_b(val_num)\n\n"
            "def cycle_b(val_num: int) -> bool:\n"
            "    return cycle_a(val_num) if val_num < 0 else True\n"
        ),
        "src/app.py": (
            "from src.stripe_impl import verify_amount\n\n"
            "def main() -> bool:\n"
            '    """Primary CLI billing entrypoint."""\n'
            "    return verify_amount(100)\n"
        ),
        "tests/test_billing.py": (
            "from src.stripe_impl import verify_amount\n\n"
            "def test_verify_positive() -> None:\n"
            "    assert verify_amount(50) is True\n"
        ),
    }
    parser = TreeSitterCodeParser()
    settings = load_settings()
    with SqliteIndexStore(workspace, settings=settings, clock=lambda: NOW) as store:
        store.bootstrap()
        for rel_path, source_text in files.items():
            file_abs = workspace / rel_path
            file_abs.parent.mkdir(parents=True, exist_ok=True)
            file_abs.write_text(source_text, encoding="utf-8")
            parsed = parser.parse_file(rel_path, source_text.encode("utf-8"), NOW)
            store.upsert_parsed_file(parsed)


def _init_git_repo(workspace: Path) -> None:
    subprocess.run(["git", "init"], cwd=workspace, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=workspace,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Tester"], cwd=workspace, check=True, capture_output=True
    )
    subprocess.run(["git", "add", "."], cwd=workspace, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"], cwd=workspace, check=True, capture_output=True
    )


def test_zoom_service_overview_skeleton_symbol_and_cyclic_trace(tmp_path: Path) -> None:
    """Verify Zoom 1 (no-.md), Zoom 2, Zoom 3, Zoom 4 cycles/tests/inherits, and Zoom 5."""
    _seed_zoom_repo(tmp_path)
    settings = load_settings()
    counter = TiktokenCounter(settings.token_encoding)
    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store,
        SqliteZoomReader(tmp_path, settings=settings) as reader,
    ):
        svc = ContextZoomService(store, reader, counter, settings=settings)

        z1 = svc.overview(max_tokens=1200)
        assert z1.found is True
        assert z1.zoom_level == 1
        assert z1.total_tokens <= 1200
        assert "def main()" in z1.rendered_text
        assert "Project Summary" not in z1.rendered_text

        z2 = svc.overview("src", max_tokens=1000)
        assert z2.found is True
        assert z2.zoom_level == 2
        assert z2.total_tokens <= 1000
        assert "src/stripe_impl.py" in z2.rendered_text

        z3 = svc.skeleton(r"src\stripe_impl.py", max_tokens=600)
        assert z3.found is True
        assert z3.zoom_level == 3
        assert z3.total_tokens <= 600
        assert "StripeGateway" in z3.rendered_text

        z4_cycle = svc.trace("cycle_a", direction=ZoomDirection.BOTH, max_depth=3, max_tokens=600)
        assert z4_cycle.found is True
        assert z4_cycle.total_tokens <= 600
        assert "cycle_b" in z4_cycle.rendered_text

        z4_impact = svc.impact("verify_amount", max_tokens=800)
        assert "tests/test_billing.py" in z4_impact.rendered_text

        z4_inherits = svc.impact("PaymentGateway", max_tokens=800)
        assert "StripeGateway" in z4_inherits.rendered_text

        z5 = svc.symbol("StripeGateway.charge", max_tokens=500)
        assert z5.found is True
        assert z5.zoom_level == 5
        assert "return verify_amount(amount)" in z5.rendered_text


def test_zoom_service_changes_real_git_repo_and_non_git_graceful(tmp_path: Path) -> None:
    """Verify Zoom 8 git diff hunk mapping, lockfile cap, commit fallback, and non-git repo."""
    _seed_zoom_repo(tmp_path)
    settings = load_settings()
    counter = TiktokenCounter(settings.token_encoding)
    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store,
        SqliteZoomReader(tmp_path, settings=settings) as reader,
    ):
        svc_nogit = ContextZoomService(
            store, reader, counter, SubprocessGitInspector(tmp_path), settings=settings
        )
        no_git_res = svc_nogit.changes(max_tokens=400)
        assert no_git_res.found is False

        _init_git_repo(tmp_path)
        clean_res = svc_nogit.changes(max_tokens=400)
        assert clean_res.found is True
        assert "Working tree is clean" in clean_res.rendered_text

        fallback_res = svc_nogit.changes(fallback_to_last_commit=True, max_tokens=600)
        assert fallback_res.found is True
        assert "src/app.py" in fallback_res.rendered_text

        stripe_path = tmp_path / "src" / "stripe_impl.py"
        updated_text = stripe_path.read_text(encoding="utf-8").replace(
            "return verify_amount(amount)",
            "return amount > 0 and verify_amount(amount)",
        )
        stripe_path.write_text(updated_text, encoding="utf-8")
        (tmp_path / "package-lock.json").write_text("{\n" * 5000 + "}\n", encoding="utf-8")

        dirty_res = svc_nogit.changes(max_tokens=700)
        assert dirty_res.found is True
        assert dirty_res.total_tokens <= 700
        assert "StripeGateway.charge" in dirty_res.rendered_text
        assert "package-lock.json" in dirty_res.rendered_text


def test_zoom_service_subfolder_counts_and_multipart_lookup(tmp_path: Path) -> None:
    """Verify subfolder symbol counts in Zoom 2 and multi-part expansion in Zoom 5."""
    settings = load_settings()
    counter = TiktokenCounter(settings.token_encoding)
    digest = hashlib.sha256(b"big_pipeline").hexdigest()
    parent_id = "src/billing/core.py::run_pipeline"
    stub = SymbolChunk(
        symbol_id=parent_id,
        symbol_key=parent_id,
        file_path="src/billing/core.py",
        language="python",
        kind=SymbolKind.FUNCTION,
        name="run_pipeline",
        qualified_name="run_pipeline",
        signature="def run_pipeline() -> int:",
        body="def run_pipeline() -> int:\n    ... (2 parts)\n",
        start_line=1,
        end_line=20,
        content_hash=digest,
        token_count=12,
        part_count=2,
        is_partial=False,
    )
    part1 = stub.model_copy(
        update={
            "symbol_id": f"{parent_id}#part_1",
            "symbol_key": f"{parent_id}#part_1",
            "qualified_name": "run_pipeline#part_1",
            "body": "def run_pipeline() -> int:\n    step_alpha()\n",
            "start_line": 1,
            "end_line": 10,
            "parent_symbol_id": parent_id,
            "part_index": 1,
            "part_count": 2,
        }
    )
    part2 = stub.model_copy(
        update={
            "symbol_id": f"{parent_id}#part_2",
            "symbol_key": f"{parent_id}#part_2",
            "qualified_name": "run_pipeline#part_2",
            "body": "    return step_omega()\n",
            "start_line": 11,
            "end_line": 20,
            "parent_symbol_id": parent_id,
            "part_index": 2,
            "part_count": 2,
        }
    )
    skel = FileSkeleton(
        file_path="src/billing/core.py",
        language="python",
        file_hash=digest,
        skeleton_text="def run_pipeline() -> int: ...",
        token_count=8,
        line_count=20,
        indexed_at=NOW,
    )
    with SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store:
        store.bootstrap()
        store.upsert_parsed_file(ParsedFile(file_skeleton=skel, symbols=(stub, part1, part2)))
    with (
        SqliteIndexStore(tmp_path, settings=settings, clock=lambda: NOW) as store,
        SqliteZoomReader(tmp_path, settings=settings) as reader,
    ):
        svc = ContextZoomService(store, reader, counter, settings=settings)
        folder_res = svc.overview("src", max_tokens=600)
        assert "1 files, 3 symbols" in folder_res.rendered_text
        sym_res = svc.symbol("run_pipeline", max_tokens=600)
        assert sym_res.found is True
        assert "step_alpha()" in sym_res.rendered_text
        assert "step_omega()" in sym_res.rendered_text
        assert "... (2 parts)" not in sym_res.rendered_text
