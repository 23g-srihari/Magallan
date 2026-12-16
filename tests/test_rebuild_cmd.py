"""Tests for magallan rebuild covering confirmation, mode switching, .bak safety, and guards."""

import io
import json
from pathlib import Path
from typing import Any, TextIO, cast

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.storage import (
    WorkspaceJobLock,
    create_db_backup,
    resolve_backup_path,
    resolve_workspace_storage_settings,
)
from magallan.app import (
    IndexingDependencies,
    RebuildCommandOptions,
    execute_workspace_rebuild,
    plan_workspace_rebuild,
)
from magallan.cli import run_cli
from magallan.domain.indexing import RebuildCliStatus
from tests.test_multicore_and_gpu_burst import _ConfigurableEmbedBackend, _FakeCodeParser


class _FakeTtyStream:
    """Fake interactive terminal stream for confirmation, mode choice, and Ctrl+C."""

    def __init__(self, text: str = "", *, raise_ctrl_c: bool = False) -> None:
        self._buf = io.StringIO(text)
        self._raise = raise_ctrl_c

    def isatty(self) -> bool:
        return True

    def readline(self) -> str:
        if self._raise:
            raise KeyboardInterrupt
        return self._buf.readline()


def _tty(text: str = "", *, raise_ctrl_c: bool = False) -> TextIO:
    return cast(TextIO, _FakeTtyStream(text, raise_ctrl_c=raise_ctrl_c))


def _cli(args: list[str], *, stdin: TextIO | None = None) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    code = run_cli(args, stdout=out_buf, stderr=err_buf, stdin=stdin or io.StringIO(""))
    return code, out_buf.getvalue(), err_buf.getvalue()


def _smart_deps(free_bytes: int = 50_000_000_000) -> IndexingDependencies:
    return IndexingDependencies(
        parser=_FakeCodeParser(),
        embedder_factory=lambda cfg, _p: FastEmbedAdapter(
            cfg, model_factory=lambda **_kw: _ConfigurableEmbedBackend()
        ),
        free_bytes_fn=lambda: free_bytes,
    )


def test_rebuild_confirm_cancel_ctrl_c_interactive_mode_and_bak_safe(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Confirm before wiping, allow interactive mode picker, and keep .bak intact."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "rebuild_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "app.py").write_text(
        "def main() -> int:\n    return 1\n", encoding="utf-8"
    )

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    cfg, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    bak_path = create_db_backup(repo_root, settings=cfg, free_bytes_fn=lambda: 50_000_000_000)
    old_bytes = db_path.read_bytes()

    assert _cli(["rebuild", "--workspace", str(repo_root), "--mode", "fast"])[0] == 2
    assert db_path.read_bytes() == old_bytes

    cancel_code, cancel_out, _ = _cli(["rebuild", "--workspace", str(repo_root)], stdin=_tty("n\n"))
    assert cancel_code == 0
    assert "untouched" in cancel_out
    assert db_path.exists()

    ctrl_code, ctrl_out, _ = _cli(
        ["rebuild", "--workspace", str(repo_root)], stdin=_tty(raise_ctrl_c=True)
    )
    assert ctrl_code == 130
    assert "untouched" in ctrl_out

    ok_code, ok_out, _ = _cli(["rebuild", "--workspace", str(repo_root)], stdin=_tty("y\n1\n"))
    assert ok_code == 0
    assert "Magallan Rebuild Complete" in ok_out
    assert "symbols" not in ok_out.lower()
    assert bak_path.exists()
    assert resolve_backup_path(repo_root, settings=cfg) == bak_path


def test_rebuild_smart_to_fast_switch_corrupt_recovery_and_safety_guards(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Guard low SSD & active locks before wiping, switch Smart->Fast, and fix corrupt DB."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    assert _cli(["rebuild", "--workspace", str(empty_repo), "--yes"])[0] == 0

    repo_root = tmp_path / "switch_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "alpha.py").write_text(
        "def alpha() -> int:\n    return 1\n", encoding="utf-8"
    )

    plan1 = plan_workspace_rebuild(
        RebuildCommandOptions(workspace_root=repo_root, deps_factory=lambda _r: _smart_deps())
    )
    smart_res = execute_workspace_rebuild(
        plan1,
        RebuildCommandOptions(
            workspace_root=repo_root, requested_mode="smart", deps_factory=lambda _r: _smart_deps()
        ),
    )
    assert smart_res.status == RebuildCliStatus.REBUILT
    assert smart_res.mode == "smart"
    assert smart_res.embedded_symbols > 0

    db_path = Path(smart_res.db_path)
    low_ssd = execute_workspace_rebuild(
        plan1,
        RebuildCommandOptions(
            workspace_root=repo_root,
            requested_mode="fast",
            deps_factory=lambda _r: _smart_deps(free_bytes=1024),
        ),
    )
    assert low_ssd.status == RebuildCliStatus.FAILED
    assert "Insufficient free SSD space" in low_ssd.message
    assert db_path.exists()

    with WorkspaceJobLock(db_path) as acquired:
        assert acquired is True
        locked_code, locked_json, _ = _cli(
            ["rebuild", "--workspace", str(repo_root), "--yes", "--mode", "fast", "--json"]
        )
        assert locked_code == 2
        assert json.loads(locked_json)["status"] == "already-running"
        assert db_path.exists()

    db_path.write_bytes(b"corrupt")
    downgrade_code, downgrade_out, _ = _cli(
        ["rebuild", "--workspace", str(repo_root), "--mode", "fast", "--yes", "--json"]
    )
    assert downgrade_code == 0
    payload = json.loads(downgrade_out)
    assert payload["status"] == "rebuilt"
    assert payload["mode"] == "fast"
    assert payload["replaced_existing"] is True
    assert payload["embedded_symbols"] == 0
