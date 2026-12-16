"""CLI handler for magallan compact with before/after disk size and JSON output."""

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.app.compact_command import CompactCommandOptions, compact_workspace
from magallan.cli._init_cmd import repo_label
from magallan.domain.indexing import CompactCliStatus, CompactCommandOutcome, format_bytes_human
from magallan.errors import ConfigurationError

_EXIT_CODE_BY_COMPACT_STATUS: dict[CompactCliStatus, int] = {
    CompactCliStatus.COMPACTED: 0,
    CompactCliStatus.ALREADY_COMPACT: 0,
    CompactCliStatus.NOT_INDEXED: 2,
    CompactCliStatus.ALREADY_RUNNING: 2,
    CompactCliStatus.CORRUPT_DB: 1,
    CompactCliStatus.FAILED: 1,
}


def _render_compact_text(outcome: CompactCommandOutcome, out: TextIO, err: TextIO) -> int:
    exit_code = _EXIT_CODE_BY_COMPACT_STATUS.get(outcome.status, 1)
    if exit_code != 0 and outcome.status not in {
        CompactCliStatus.NOT_INDEXED,
        CompactCliStatus.ALREADY_RUNNING,
    }:
        print(f"Error: {outcome.message}", file=err)
        return exit_code
    repo_name = repo_label(outcome.workspace_root)
    print(f"Magallan Compact — {repo_name}", file=out)
    if outcome.status == CompactCliStatus.ALREADY_COMPACT:
        print(
            f"  Already compact ({format_bytes_human(outcome.after_bytes)}, "
            f"{outcome.storage_mode}).",
            file=out,
        )
        return 0
    if outcome.status != CompactCliStatus.COMPACTED:
        print(f"  {outcome.message}", file=out)
        return exit_code
    before_str = format_bytes_human(outcome.before_bytes)
    after_str = format_bytes_human(outcome.after_bytes)
    saved_str = format_bytes_human(outcome.reclaimed_bytes)
    print(
        f"  Size    : {before_str} -> {after_str} (saved {saved_str}, {outcome.storage_mode})",
        file=out,
    )
    print(f"  Elapsed : {outcome.elapsed_seconds:.2f}s", file=out)
    return 0


def handle_compact_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan compact cleanly across terminal and IDEs."""
    parser = argparse.ArgumentParser(prog="magallan compact")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    try:
        outcome = compact_workspace(
            CompactCommandOptions(
                workspace_root=Path(parsed.workspace), use_local=bool(parsed.local)
            )
        )
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return _EXIT_CODE_BY_COMPACT_STATUS.get(outcome.status, 1)
    return _render_compact_text(outcome, out, err)
