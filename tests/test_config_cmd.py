"""End-to-end and edge-case tests for magallan config."""

import io
import json
from pathlib import Path
from typing import Any

import pytest

from magallan.adapters.storage import (
    read_workspace_config_snapshot,
    resolve_workspace_storage_settings,
)
from magallan.app import IndexingDependencies, IndexingService
from magallan.cli import run_cli
from magallan.domain.indexing import IndexingMode
from magallan.errors import ConfigurationError
from tests.test_multicore_and_gpu_burst import _FakeCodeParser


def test_config_is_read_only_and_switches_global_vs_local(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Verify magallan config creates zero folders and cleanly toggles --local vs AppData."""
    data_home = tmp_path / "appdata"
    repo_root = tmp_path / "my-repo"
    repo_root.mkdir()
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))

    global_out = io.StringIO()
    code = run_cli(
        ["config", "--workspace", str(repo_root)], stdout=global_out, stderr=io.StringIO()
    )
    assert code == 0
    text = global_out.getvalue()
    assert "Workspace & Storage" in text
    assert "Global AppData" in text
    assert "(not created yet)" in text
    assert "MAGALLAN_DATA_DIR" in text
    assert "Ignore File     : none" in text
    assert "CPU, GPU & Worker Threads" in text
    assert "GPU Hardware" in text
    assert "max_tokens" not in text
    assert "sqlite" not in text.lower()
    assert not data_home.exists()
    assert not (repo_root / ".magallan").exists()

    local_out = io.StringIO()
    assert (
        run_cli(
            ["config", "--workspace", str(repo_root), "--local"],
            stdout=local_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    local_text = local_out.getvalue()
    assert "Local (.magallan/)" in local_text
    assert ".magallan/index.db" in local_text
    assert "Indexes Root" not in local_text
    assert not (repo_root / ".magallan").exists()


def test_config_detects_existing_db_ignore_file_and_json_output(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Detect existing index DB, .magallanignore file, and emit clean JSON without extra noise."""
    data_home = tmp_path / "appdata"
    repo_root = tmp_path / "indexed_app"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "main.py").write_text(
        "def run() -> int:\n    return 1\n", encoding="utf-8"
    )
    (repo_root / ".magallanignore").write_text("dist/\n", encoding="utf-8")
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))

    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, data_dir_override=data_home)
    deps = IndexingDependencies(parser=_FakeCodeParser(), free_bytes_fn=lambda: 50_000_000_000)
    with IndexingService(repo_root, settings=cfg, deps=deps) as svc:
        svc.index(IndexingMode.INSTANT)

    json_out = io.StringIO()
    assert (
        run_cli(
            ["config", "--workspace", str(repo_root), "--json"],
            stdout=json_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    payload = json.loads(json_out.getvalue())
    assert payload["storage_mode"] == "global"
    assert payload["db_path"] == db_path.as_posix()
    assert payload["db_exists"] is True
    assert payload["has_magallanignore"] is True
    assert payload["data_dir_overridden"] is True
    assert payload["smart_burst_threads"] >= 1
    assert isinstance(payload["gpu_providers"], list)
    assert "max_tokens" not in payload
    assert "embedding_model" not in payload


def test_config_validates_workspace_errors_and_cpu_thread_bounds(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Reject missing/file workspace paths cleanly and cap CPU thread bounds safely."""
    missing_dir = tmp_path / "does_not_exist"
    err_out = io.StringIO()
    assert (
        run_cli(["config", "--workspace", str(missing_dir)], stdout=io.StringIO(), stderr=err_out)
        == 2
    )
    assert "does not exist" in err_out.getvalue()

    plain_file = tmp_path / "file.txt"
    plain_file.write_text("hello", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="does not exist"):
        read_workspace_config_snapshot(plain_file)

    repo_root = tmp_path / "cpu_repo"
    repo_root.mkdir()
    unknown_snap = read_workspace_config_snapshot(
        repo_root, cpu_count_override=0, gpu_providers_override=()
    )
    assert unknown_snap.detected_cpu_cores is None
    assert unknown_snap.fast_workers == 1
    assert unknown_snap.smart_cpu_threads == 2
    assert unknown_snap.smart_burst_threads == 2
    assert unknown_snap.gpu_providers == ()

    single_snap = read_workspace_config_snapshot(repo_root, cpu_count_override=1)
    assert single_snap.fast_workers == 1
    assert single_snap.smart_cpu_threads == 2
    assert single_snap.smart_burst_threads == 1

    many_snap = read_workspace_config_snapshot(
        repo_root, cpu_count_override=32, gpu_providers_override=("CUDAExecutionProvider",)
    )
    assert many_snap.fast_workers == 6
    assert many_snap.smart_cpu_threads == 4
    assert many_snap.smart_burst_threads == 8
    assert many_snap.gpu_providers == ("CUDAExecutionProvider",)

    monkeypatch.setattr("os.cpu_count", lambda: None)
    monkeypatch.setattr(
        "magallan.adapters.storage.app_data.detect_gpu_provider_candidates",
        lambda: ("CUDAExecutionProvider",),
    )
    unknown_cli_out = io.StringIO()
    assert (
        run_cli(
            ["config", "--workspace", str(repo_root)],
            stdout=unknown_cli_out,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert "unknown (2-core safe baseline)" in unknown_cli_out.getvalue()
    assert "CUDAExecutionProvider" in unknown_cli_out.getvalue()
