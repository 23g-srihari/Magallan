"""CLI handler for magallan remove single-repo and --all index deletion."""

import argparse
import io
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.app.remove_command import (
    RemoveCommandOptions,
    inspect_remove_target,
    remove_workspace_indexes,
)
from magallan.cli._init_cmd import repo_label
from magallan.domain.indexing import RemoveCliStatus, RemoveCommandOutcome, format_bytes_human
from magallan.errors import ConfigurationError

_USAGE_ERROR_EXIT_CODE = 2
_EXIT_CODE_BY_REMOVE_STATUS: dict[RemoveCliStatus, int] = {
    RemoveCliStatus.REMOVED: 0,
    RemoveCliStatus.NOT_INDEXED: 0,
    RemoveCliStatus.CANCELLED: 0,
    RemoveCliStatus.ALREADY_RUNNING: 2,
    RemoveCliStatus.FAILED: 1,
}


def _confirm_remove(
    options: RemoveCommandOptions,
    *,
    yes_flag: bool,
    out: TextIO,
    inp: TextIO,
) -> tuple[bool, str, int]:
    has_targets, count, total_bytes, label = inspect_remove_target(options)
    if not has_targets or yes_flag:
        return True, "", 0
    is_tty = getattr(inp, "isatty", None)
    if not callable(is_tty) or not is_tty():
        return (
            False,
            "Pass --yes to confirm removing stored index data in non-interactive mode.",
            _USAGE_ERROR_EXIT_CODE,
        )
    size_str = format_bytes_human(total_bytes)
    target_desc = f"all {count} indexed workspaces" if options.remove_all else repo_label(label)
    keep_note = " (keeping .bak snapshot)" if options.keep_backup else ""
    out.write(f"Remove stored index for {target_desc} ({size_str}){keep_note}? [y/N]: ")
    out.flush()
    try:
        raw_line = inp.readline()
    except KeyboardInterrupt:
        out.write("\n")
        out.flush()
        return False, "Cancelled — existing index untouched.", 130
    except EOFError:
        out.write("\n")
        out.flush()
        return False, "Cancelled — existing index untouched.", 0
    if raw_line.strip().lower() in {"y", "yes"}:
        return True, "", 0
    return False, "Cancelled — existing index untouched.", 0


def _render_remove_text(outcome: RemoveCommandOutcome, out: TextIO, err: TextIO) -> int:
    exit_code = _EXIT_CODE_BY_REMOVE_STATUS.get(outcome.status, 1)
    if exit_code != 0 and outcome.status != RemoveCliStatus.ALREADY_RUNNING:
        print(f"Error: {outcome.message}", file=err)
        return exit_code
    header = "All Workspaces" if outcome.scope == "all" else repo_label(outcome.workspace_root)
    print(f"Magallan Remove — {header}", file=out)
    if outcome.status != RemoveCliStatus.REMOVED:
        print(f"  {outcome.message}", file=out)
        return exit_code
    freed_str = format_bytes_human(outcome.freed_bytes)
    print(f"  Removed : {outcome.removed_count} workspace(s) ({freed_str} freed)", file=out)
    if outcome.kept_backup:
        print("  Backup  : Kept .bak snapshot (run 'magallan restore' to recover).", file=out)
    print(f"  Elapsed : {outcome.elapsed_seconds:.2f}s", file=out)
    return 0


def handle_remove_command(
    args: Sequence[str],
    out: TextIO,
    err: TextIO,
    inp: TextIO | None = None,
) -> int:
    """Execute magallan remove cleanly across terminal and IDEs."""
    parser = argparse.ArgumentParser(prog="magallan remove")
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--all", action="store_true", dest="remove_all")
    parser.add_argument("--keep-backup", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    if parsed.remove_all and (parsed.workspace is not None or parsed.local):
        print("Error: Cannot combine --all with --workspace or --local.", file=err)
        return _USAGE_ERROR_EXIT_CODE

    options = RemoveCommandOptions(
        workspace_root=Path(parsed.workspace) if parsed.workspace is not None else None,
        use_local=bool(parsed.local),
        remove_all=bool(parsed.remove_all),
        keep_backup=bool(parsed.keep_backup),
    )
    try:
        confirmed, cancel_msg, cancel_code = _confirm_remove(
            options,
            yes_flag=bool(parsed.yes),
            out=out,
            inp=inp if inp is not None else io.StringIO(""),
        )
        if not confirmed:
            out_stream = err if cancel_code == _USAGE_ERROR_EXIT_CODE else out
            print(cancel_msg, file=out_stream)
            return cancel_code
        outcome = remove_workspace_indexes(options)
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return _USAGE_ERROR_EXIT_CODE
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return _EXIT_CODE_BY_REMOVE_STATUS.get(outcome.status, 1)
    return _render_remove_text(outcome, out, err)
