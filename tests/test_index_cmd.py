"""Exhaustive end-to-end and edge-case tests for magallan index."""

import io
import json
from pathlib import Path
from typing import Any

import pytest

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.storage import resolve_workspace_storage_settings
from magallan.app import (
    IndexCommandOptions,
    IndexingDependencies,
    execute_workspace_index,
    plan_workspace_index,
)
from magallan.cli import run_cli
from magallan.domain.indexing import IndexCliStatus
from magallan.errors import ConfigurationError, ModelUnavailableError
from tests.test_multicore_and_gpu_burst import _ConfigurableEmbedBackend, _FakeCodeParser


class _FakeTtyText(io.StringIO):
    def isatty(self) -> bool:
        return True


def _seed_sample_repo(repo_root: Path) -> None:
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "alpha.py").write_text(
        "def alpha() -> int:\n    return 1\n", encoding="utf-8"
    )
    (repo_root / "src" / "beta.py").write_text(
        "def beta() -> int:\n    return 2\n", encoding="utf-8"
    )


def _isolate_data_dir(tmp_path: Path, monkeypatch: Any) -> Path:
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    return data_home


def test_index_rejects_invalid_paths_bad_mode_and_empty_repo(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Reject missing paths, bad mode, broad dirs, and handle 0-file repos safely."""
    data_home = _isolate_data_dir(tmp_path, monkeypatch)
    err_missing = io.StringIO()
    assert (
        run_cli(
            ["index", "--workspace", str(tmp_path / "missing"), "--mode", "fast"],
            stdout=io.StringIO(),
            stderr=err_missing,
        )
        == 2
    )
    assert "does not exist" in err_missing.getvalue()

    repo_root = tmp_path / "empty_repo"
    repo_root.mkdir()
    err_mode = io.StringIO()
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root), "--mode", "turbo"],
            stdout=io.StringIO(),
            stderr=err_mode,
        )
        == 2
    )
    assert "Use 'fast' or 'smart'" in err_mode.getvalue()

    empty_out = io.StringIO()
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root), "--mode", "fast"],
            stdout=empty_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert "No supported source files" in empty_out.getvalue()
    assert not data_home.exists()

    fake_home = tmp_path / "home"
    desktop = fake_home / "Desktop"
    desktop.mkdir(parents=True)
    with pytest.raises(ConfigurationError, match="Desktop"):
        plan_workspace_index(IndexCommandOptions(workspace_root=desktop, home_dir=fake_home))


def test_index_plan_menu_non_tty_guard_and_fast_execution(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Support --plan JSON for IDEs, non-TTY safety, interactive menu, and Fast mode DB."""
    data_home = _isolate_data_dir(tmp_path, monkeypatch)
    repo_root = tmp_path / "fast_repo"
    _seed_sample_repo(repo_root)

    plan_json_out = io.StringIO()
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root), "--plan", "--json"],
            stdout=plan_json_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    plan_payload = json.loads(plan_json_out.getvalue())
    assert plan_payload["estimate"]["total_files"] == 2
    assert plan_payload["existing_mode"] == "none"
    assert not data_home.exists()

    non_tty_err = io.StringIO()
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root)],
            stdout=io.StringIO(),
            stderr=non_tty_err,
            stdin=io.StringIO(""),
        )
        == 2
    )
    assert "Pass --mode fast or --mode smart" in non_tty_err.getvalue()

    bad_choice_err = io.StringIO()
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root)],
            stdout=_FakeTtyText(),
            stderr=bad_choice_err,
            stdin=_FakeTtyText("3\n"),
        )
        == 2
    )
    assert "Invalid choice" in bad_choice_err.getvalue()

    tty_out = _FakeTtyText()
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root)],
            stdout=tty_out,
            stderr=io.StringIO(),
            stdin=_FakeTtyText("1\n"),
        )
        == 0
    )
    rendered = tty_out.getvalue()
    assert "Fast Mode" in rendered
    assert "Smart Mode" in rendered
    assert "MB index size" in rendered
    assert "symbols" not in rendered
    assert "Symbols" not in rendered
    assert "Magallan Index Complete" in rendered
    assert not (repo_root / ".magallan").exists()


def test_index_already_indexed_guards_and_fast_to_smart_upgrade(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard duplicate runs in same mode while upgrading Fast -> Smart cleanly."""
    data_home = _isolate_data_dir(tmp_path, monkeypatch)
    repo_root = tmp_path / "upgrade_repo"
    _seed_sample_repo(repo_root)

    def _deps(_root: Path) -> IndexingDependencies:
        return IndexingDependencies(
            parser=_FakeCodeParser(),
            embedder_factory=lambda cfg, _p: _fake_embedder(cfg),
            free_bytes_fn=lambda: 50_000_000_000,
        )

    plan1 = plan_workspace_index(
        IndexCommandOptions(
            workspace_root=repo_root, data_dir_override=data_home, deps_factory=_deps
        )
    )
    fast_res = execute_workspace_index(
        plan1,
        IndexCommandOptions(
            workspace_root=repo_root,
            requested_mode="fast",
            data_dir_override=data_home,
            deps_factory=_deps,
        ),
    )
    assert fast_res.status == IndexCliStatus.INDEXED
    assert fast_res.total_files == 2
    assert fast_res.embedded_symbols == 0

    again_out = io.StringIO()
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root), "--mode", "fast"],
            stdout=again_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert "Already indexed in Fast mode" in again_out.getvalue()

    plan2 = plan_workspace_index(
        IndexCommandOptions(
            workspace_root=repo_root, data_dir_override=data_home, deps_factory=_deps
        )
    )
    assert plan2.existing_mode == "fast"
    upgrade_res = execute_workspace_index(
        plan2,
        IndexCommandOptions(
            workspace_root=repo_root,
            requested_mode="smart",
            data_dir_override=data_home,
            deps_factory=_deps,
        ),
    )
    assert upgrade_res.status == IndexCliStatus.UPGRADED
    assert upgrade_res.embedded_symbols > 0

    smart_again = io.StringIO()
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root), "--mode", "smart", "--json"],
            stdout=smart_again,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert json.loads(smart_again.getvalue())["status"] == "already-indexed"


def _fake_embedder(cfg: Any) -> Any:
    return FastEmbedAdapter(cfg, model_factory=lambda **_kw: _ConfigurableEmbedBackend())


def test_index_pause_corrupt_ssd_guard_and_offline_smart_model(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Handle mid-run pause, paused guard, low SSD, offline Smart AI, and corrupt DB."""
    data_home = _isolate_data_dir(tmp_path, monkeypatch)
    repo_paused = tmp_path / "paused_repo"
    _seed_sample_repo(repo_paused)

    def _pause_deps(_root: Path) -> IndexingDependencies:
        return IndexingDependencies(parser=_FakeCodeParser(), free_bytes_fn=lambda: 50_000_000_000)

    plan_p = plan_workspace_index(
        IndexCommandOptions(workspace_root=repo_paused, data_dir_override=data_home)
    )
    paused_res = execute_workspace_index(
        plan_p,
        IndexCommandOptions(
            workspace_root=repo_paused,
            requested_mode="fast",
            data_dir_override=data_home,
            deps_factory=_pause_deps,
            pause_requested=lambda: True,
        ),
    )
    assert paused_res.status == IndexCliStatus.PAUSED
    assert (
        run_cli(
            ["index", "--workspace", str(repo_paused), "--mode", "fast"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 2
    )

    repo_low = tmp_path / "low_disk_repo"
    _seed_sample_repo(repo_low)
    plan_l = plan_workspace_index(IndexCommandOptions(workspace_root=repo_low, use_local=True))
    low_res = execute_workspace_index(
        plan_l,
        IndexCommandOptions(
            workspace_root=repo_low,
            requested_mode="fast",
            use_local=True,
            deps_factory=lambda _r: IndexingDependencies(
                parser=_FakeCodeParser(), free_bytes_fn=lambda: 1024
            ),
        ),
    )
    assert low_res.status == IndexCliStatus.FAILED
    assert "Insufficient free SSD space" in low_res.message

    repo_offline = tmp_path / "offline_smart_repo"
    _seed_sample_repo(repo_offline)

    def _broken_embedder(_cfg: Any, _probe: Any) -> Any:
        raise ModelUnavailableError("offline model missing")

    plan_o = plan_workspace_index(
        IndexCommandOptions(workspace_root=repo_offline, data_dir_override=data_home)
    )
    off_res = execute_workspace_index(
        plan_o,
        IndexCommandOptions(
            workspace_root=repo_offline,
            requested_mode="smart",
            data_dir_override=data_home,
            deps_factory=lambda _r: IndexingDependencies(
                parser=_FakeCodeParser(),
                embedder_factory=_broken_embedder,
                free_bytes_fn=lambda: 50_000_000_000,
            ),
        ),
    )
    assert off_res.status == IndexCliStatus.FAILED
    assert off_res.total_files == 2

    _, _, corrupt_db = resolve_workspace_storage_settings(repo_low, use_local=True)
    corrupt_db.write_bytes(b"corrupted")
    assert (
        run_cli(
            ["index", "--workspace", str(repo_low), "--local", "--mode", "fast"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == 1
    )
