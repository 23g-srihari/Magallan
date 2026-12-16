"""CLI handler for magallan pause with safe checkpoint state and JSON output."""

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.app.pause_command import PauseCommandOptions, pause_workspace
from magallan.cli._init_cmd import repo_label
from magallan.domain.indexing import PauseCliStatus, PauseCommandOutcome
from magallan.errors import ConfigurationError

_EXIT_CODE_BY_PAUSE_STATUS: dict[PauseCliStatus, int] = {
    PauseCliStatus.PAUSED: 0,
    PauseCliStatus.ALREADY_PAUSED: 0,
    PauseCliStatus.NOTHING_RUNNING: 0,
    PauseCliStatus.ALREADY_STOPPED: 0,
    PauseCliStatus.NOT_INDEXED: 0,
    PauseCliStatus.CORRUPT_DB: 1,
}


def _render_pause_text(outcome: PauseCommandOutcome, out: TextIO, err: TextIO) -> int:
    exit_code = _EXIT_CODE_BY_PAUSE_STATUS.get(outcome.status, 1)
    if exit_code != 0:
        print(f"Error: {outcome.message}", file=err)
        return exit_code
    repo_name = repo_label(outcome.workspace_root)
    print(f"Magallan Pause — {repo_name}", file=out)
    if outcome.status in {PauseCliStatus.PAUSED, PauseCliStatus.ALREADY_PAUSED}:
        print(f"  Mode     : {outcome.mode.title()}", file=out)
        print(f"  Progress : phase {outcome.phase}/2 ({outcome.progress_pct:.1f}%)", file=out)
        if outcome.paused_at is not None:
            stamp = outcome.paused_at.astimezone().strftime("%Y-%m-%d %H:%M:%S")
            print(f"  Paused   : {stamp}", file=out)
        print("Next: Run 'magallan resume' later to continue from this checkpoint.", file=out)
        return 0
    print(f"  {outcome.message}", file=out)
    return 0


def handle_pause_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan pause cleanly for CLI terminals and IDEs."""
    parser = argparse.ArgumentParser(prog="magallan pause")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    try:
        outcome = pause_workspace(
            PauseCommandOptions(workspace_root=Path(parsed.workspace), use_local=bool(parsed.local))
        )
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return _EXIT_CODE_BY_PAUSE_STATUS.get(outcome.status, 1)
    return _render_pause_text(outcome, out, err)
