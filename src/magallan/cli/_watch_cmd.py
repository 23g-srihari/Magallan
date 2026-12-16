"""CLI handler for magallan watch with live stream, SSD hard stop, and Ctrl+C exit."""

import argparse
import signal
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.app.watch_command import WatchCommandOptions, watch_workspace
from magallan.domain.indexing import (
    WatchBatchEvent,
    WatchCliStatus,
    WatchCommandOutcome,
    format_bytes_human,
)
from magallan.errors import ConfigurationError

_EXIT_CODE_BY_WATCH_STATUS: dict[WatchCliStatus, int] = {
    WatchCliStatus.STOPPED: 0,
    WatchCliStatus.NOT_INDEXED: 2,
    WatchCliStatus.PAUSED_EXISTS: 2,
    WatchCliStatus.MODE_LOCKED: 2,
    WatchCliStatus.CORRUPT_DB: 1,
    WatchCliStatus.SSD_LOW: 1,
    WatchCliStatus.WORKSPACE_MISSING: 1,
    WatchCliStatus.FAILED: 1,
}


def _emit_watch_event_line(
    event: WatchBatchEvent,
    *,
    as_json: bool,
    quiet: bool,
    out: TextIO,
    err: TextIO,
) -> None:
    if as_json:
        print(event.model_dump_json(), file=out, flush=True)
        return
    stamp = event.timestamp.astimezone().strftime("%H:%M:%S")
    if event.status in {WatchCliStatus.SSD_LOW, WatchCliStatus.WORKSPACE_MISSING}:
        print(f"[{stamp}] ALERT: {event.message}", file=err, flush=True)
        return
    if quiet:
        return
    if event.status == WatchCliStatus.UP_TO_DATE:
        print(event.message, file=out, flush=True)
        return
    if event.status == WatchCliStatus.FAILED:
        print(f"[{stamp}] Warn: {event.message}", file=err, flush=True)
        return
    vec_note = f", {event.embedded_symbols} AI vectors" if event.embedded_symbols > 0 else ""
    size_note = format_bytes_human(event.db_size_bytes)
    print(
        f"[{stamp}] Synced {event.added_files} added, {event.updated_files} updated, "
        f"{event.deleted_files} deleted{vec_note} ({size_note}, {event.elapsed_seconds:.2f}s)",
        file=out,
        flush=True,
    )


def _render_watch_final(
    outcome: WatchCommandOutcome,
    *,
    as_json: bool,
    out: TextIO,
    err: TextIO,
) -> int:
    exit_code = _EXIT_CODE_BY_WATCH_STATUS.get(outcome.status, 1)
    if as_json:
        print(outcome.model_dump_json(), file=out, flush=True)
        return exit_code
    if outcome.status in {WatchCliStatus.NOT_INDEXED, WatchCliStatus.PAUSED_EXISTS}:
        print(f"Magallan Watch\n  {outcome.message}", file=out)
        return exit_code
    if exit_code != 0:
        if outcome.stopped_at is not None:
            stamp = outcome.stopped_at.astimezone().strftime("%Y-%m-%d %H:%M:%S")
            print(f"Stopped at {stamp}: {outcome.message}", file=err)
        else:
            print(f"Error: {outcome.message}", file=err)
        return exit_code
    print(outcome.message, file=out)
    return 0


def handle_watch_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan watch until Ctrl+C or a safety stop triggers."""
    parser = argparse.ArgumentParser(prog="magallan watch")
    parser.add_argument("--mode", default=None)
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--debounce-ms", type=int, default=None)
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    stop_state = {"flag": False}

    def _on_sigint(_signum: int, _frame: object) -> None:
        stop_state["flag"] = True

    prev_handler = None
    try:
        prev_handler = signal.signal(signal.SIGINT, _on_sigint)
    except ValueError:
        prev_handler = None

    options = WatchCommandOptions(
        workspace_root=Path(parsed.workspace),
        requested_mode=parsed.mode,
        use_local=bool(parsed.local),
        debounce_ms=parsed.debounce_ms,
        stop_requested=lambda: stop_state["flag"],
        on_event=lambda ev: _emit_watch_event_line(
            ev,
            as_json=bool(parsed.as_json),
            quiet=bool(parsed.quiet),
            out=out,
            err=err,
        ),
    )
    try:
        outcome = watch_workspace(options)
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    finally:
        if prev_handler is not None:
            signal.signal(signal.SIGINT, prev_handler)
    return _render_watch_final(outcome, as_json=bool(parsed.as_json), out=out, err=err)
