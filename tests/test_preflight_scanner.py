"""Tests for sub-second preflight scanning and Knuth tree extrapolation."""

import time
from pathlib import Path

import pytest

from magallan.adapters.filesystem import SafeWorkspaceScanner, preflight_scan_workspace
from magallan.domain.indexing import estimate_indexing_plan, format_fast_smart_choice_prompt
from magallan.errors import StorageError


def test_preflight_exact_scan_ignores_junk_and_counts_bytes(tmp_path: Path) -> None:
    """Count exact code files and bytes while matching full scanner ignore/vendor pruning."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text(
        "def main() -> int:\n    return 1\n", encoding="utf-8"
    )
    (tmp_path / "src" / "notes.md").write_text("# readme\n", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"name": "app"}\n', encoding="utf-8")
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "index.js").write_text(
        "export default 1;\n", encoding="utf-8"
    )
    (tmp_path / ".gitignore").write_text("ignored_dir/\n", encoding="utf-8")
    (tmp_path / "ignored_dir").mkdir()
    (tmp_path / "ignored_dir" / "skip.py").write_text("x = 1\n", encoding="utf-8")

    summary = preflight_scan_workspace(tmp_path)
    full_scan = SafeWorkspaceScanner(tmp_path).scan()
    assert summary.is_sampled is False
    assert summary.total_files == len(full_scan.candidates)
    assert summary.total_source_bytes == sum(cand.size_bytes for cand in full_scan.candidates)

    with pytest.raises(StorageError, match="does not exist"):
        preflight_scan_workspace(tmp_path / "missing_repo")


def test_preflight_budget_triggers_math_extrapolation_under_one_second(tmp_path: Path) -> None:
    """Stop BFS within time budget and extrapolate large multi-branch repos in under 1s."""
    for pkg_idx in range(20):
        pkg_dir = tmp_path / f"pkg_{pkg_idx:02d}" / "sub"
        pkg_dir.mkdir(parents=True)
        for file_idx in range(10):
            (pkg_dir / f"mod_{file_idx}.py").write_text(
                f"def fn_{file_idx}() -> int:\n    return {file_idx}\n",
                encoding="utf-8",
            )

    started = time.perf_counter()
    sampled = preflight_scan_workspace(
        tmp_path,
        bfs_budget_seconds=0.0,
        total_budget_seconds=0.5,
    )
    elapsed = time.perf_counter() - started
    assert elapsed < 1.0
    assert sampled.is_sampled is True
    assert 100 <= sampled.total_files <= 350
    assert sampled.total_source_bytes > 3000

    est = estimate_indexing_plan(
        sampled.total_files,
        total_source_bytes=sampled.total_source_bytes,
    ).model_copy(update={"is_sampled": sampled.is_sampled})
    prompt = format_fast_smart_choice_prompt(est)
    assert "(est.)" in prompt
