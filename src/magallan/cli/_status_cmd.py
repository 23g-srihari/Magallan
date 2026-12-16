"""CLI handler for magallan status and --live progress watching."""

import argparse
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from magallan.app.status_command import StatusCommandOptions, get_workspace_status
from magallan.cli._init_cmd import repo_label
from magallan.domain.indexing import StatusCliState, StatusCommandOutcome, format_bytes_human
from magallan.errors import ConfigurationError

_LIVE_POLL_INTERVAL_SECONDS = 0.4
_EXIT_CODE_BY_STATUS_STATE: dict[StatusCliState, int] = {
    StatusCliState.HEALTHY: 0,
    StatusCliState.RUNNING: 0,
    StatusCliState.PAUSED: 0,
    StatusCliState.INTERRUPTED: 0,
    StatusCliState.FAILED: 1,
    StatusCliState.CORRUPT_DB: 1,
    StatusCliState.NOT_INDEXED: 2,
}


def _render_status_text(outcome: StatusCommandOutcome, out: TextIO) -> int:
    repo_name = repo_label(outcome.workspace_root)
    print(f"Magallan Status — {repo_name}", file=out)
    print(f"  State   : {outcome.state.value} — {outcome.message}", file=out)
    if outcome.state == StatusCliState.NOT_INDEXED:
        return _EXIT_CODE_BY_STATUS_STATE[outcome.state]
    if outcome.mode != "none":
        mode_note = f"{outcome.mode} ({outcome.storage_mode})"
        print(f"  Mode    : {mode_note}", file=out)
    if outcome.state != StatusCliState.CORRUPT_DB:
        total_note = f" / {outcome.total_files}" if outcome.total_files > 0 else ""
        pct = outcome.progress_pct
        print(
            f"  Files   : {outcome.indexed_files}{total_note} indexed ({pct:.1f}%)",
            file=out,
        )
        if outcome.mode == "smart":
            print(f"  Smart AI: {outcome.ai_ready_pct:.1f}% embedded", file=out)
    size_str = format_bytes_human(outcome.db_size_bytes)
    bak_note = (
        "verified .bak present"
        if outcome.backup_valid
        else ("damaged .bak" if outcome.has_backup else "none")
    )
    print(f"  Storage : {size_str} ({outcome.storage_mode}) | Backup: {bak_note}", file=out)
    if outcome.last_synced_at:
        print(f"  Synced  : {outcome.last_synced_at}", file=out)
    if outcome.stopped_at:
        print(f"  Stopped : {outcome.stopped_at} ({outcome.stop_reason})", file=out)
    return _EXIT_CODE_BY_STATUS_STATE.get(outcome.state, 1)


def _watch_live_status(
    options: StatusCommandOptions,
    *,
    as_json: bool,
    out: TextIO,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> int:
    last_snapshot = ""
    try:
        while True:
            outcome = get_workspace_status(options)
            if not as_json:
                snapshot = (
                    f"{outcome.state.value}:{outcome.indexed_files}:"
                    f"{outcome.progress_pct:.1f}:{outcome.ai_ready_pct:.1f}"
                )
                if snapshot != last_snapshot:
                    print(
                        f"  [{outcome.state.value}] {outcome.indexed_files}/"
                        f"{outcome.total_files} files ({outcome.progress_pct:.1f}%)",
                        file=out,
                    )
                    out.flush()
                    last_snapshot = snapshot
            if outcome.state != StatusCliState.RUNNING:
                if as_json:
                    print(outcome.model_dump_json(indent=2), file=out)
                    return _EXIT_CODE_BY_STATUS_STATE.get(outcome.state, 1)
                return _render_status_text(outcome, out)
            sleep_fn(_LIVE_POLL_INTERVAL_SECONDS)
    except KeyboardInterrupt:
        print("\nStopped live status watch.", file=out)
        return 130


def handle_status_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan status or --live polling cleanly without mutating index.db."""
    parser = argparse.ArgumentParser(prog="magallan status")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    options = StatusCommandOptions(
        workspace_root=Path(parsed.workspace), use_local=bool(parsed.local)
    )
    try:
        if parsed.live:
            return _watch_live_status(options, as_json=bool(parsed.as_json), out=out)
        outcome = get_workspace_status(options)
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return _EXIT_CODE_BY_STATUS_STATE.get(outcome.state, 1)
    return _render_status_text(outcome, out)
