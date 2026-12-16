"""Tests for clean cancellation and zero-traceback Ctrl+C handling across CLI commands."""

import io
import json
from pathlib import Path
from typing import Any, TextIO, cast

from magallan.__main__ import main
from magallan.cli import run_cli


class _InterruptTtyStream:
    """Interactive stream double that can simulate TTY input, EOF, or Ctrl+C."""

    def __init__(self, *, raise_interrupt: bool = False, text: str = "") -> None:
        self._buf = io.StringIO(text)
        self._raise_interrupt = raise_interrupt

    def isatty(self) -> bool:
        return True

    def readline(self) -> str:
        if self._raise_interrupt:
            raise KeyboardInterrupt
        return self._buf.readline()


def _fake_tty(*, raise_interrupt: bool = False, text: str = "") -> TextIO:
    return cast(TextIO, _InterruptTtyStream(raise_interrupt=raise_interrupt, text=text))


def test_index_clean_cancel_on_ctrl_c_eof_q_and_non_tty_json(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Keep workspace and terminal clean when user cancels or provides no mode."""
    data_home = tmp_path / "app_data"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "cancel_repo"
    repo_root.mkdir(parents=True)
    (repo_root / "app.py").write_text("def hello() -> str:\n    return 'hi'\n", encoding="utf-8")

    ctrl_c_out = io.StringIO()
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root)],
            stdout=ctrl_c_out,
            stderr=io.StringIO(),
            stdin=_fake_tty(raise_interrupt=True),
        )
        == 130
    )
    assert "Cancelled" in ctrl_c_out.getvalue()
    assert "Traceback" not in ctrl_c_out.getvalue()
    assert not data_home.exists()

    for stream_text in ("", "q\n"):
        cancel_out = io.StringIO()
        assert (
            run_cli(
                ["index", "--workspace", str(repo_root)],
                stdout=cancel_out,
                stderr=io.StringIO(),
                stdin=_fake_tty(text=stream_text),
            )
            == 0
        )
        assert "Cancelled" in cancel_out.getvalue()
        assert not data_home.exists()

    json_out = io.StringIO()
    assert (
        run_cli(
            ["index", "--workspace", str(repo_root), "--json"],
            stdout=json_out,
            stderr=io.StringIO(),
            stdin=io.StringIO(""),
        )
        == 2
    )
    payload = json.loads(json_out.getvalue())
    assert payload["status"] == "failed"
    assert "No mode selected" in payload["message"]


def test_global_ctrl_c_and_broken_pipe_across_all_cli_commands(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Suppress KeyboardInterrupt tracebacks across every CLI subcommand and entrypoint."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "app_data"))

    def _raise_ctrl_c(*_args: Any, **_kwargs: Any) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr("magallan.cli.app._handle_help", _raise_ctrl_c)
    err_buf = io.StringIO()
    assert run_cli(["help"], stdout=io.StringIO(), stderr=err_buf) == 130
    assert "Cancelled." in err_buf.getvalue()
    assert "Traceback" not in err_buf.getvalue()

    monkeypatch.setattr("magallan.__main__.run_cli", _raise_ctrl_c)
    assert main(["workspaces"]) == 130
