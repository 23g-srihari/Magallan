"""CLI handler for magallan restore with non-destructive repair and .bak recovery."""

import argparse
import io
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.app.restore_command import (
    RestoreCommandOptions,
    needs_from_backup_confirm,
    restore_workspace,
)
from magallan.cli._init_cmd import repo_label
from magallan.domain.indexing import RestoreCliStatus, RestoreCommandOutcome, format_bytes_human
from magallan.errors import ConfigurationError

_USAGE_ERROR_EXIT_CODE = 2
_EXIT_CODE_BY_RESTORE_STATUS: dict[RestoreCliStatus, int] = {
    RestoreCliStatus.HEALTHY: 0,
    RestoreCliStatus.REPAIRED_IN_PLACE: 0,
    RestoreCliStatus.RESTORED_BACKUP: 0,
    RestoreCliStatus.CANCELLED: 0,
    RestoreCliStatus.NOT_INDEXED: 2,
    RestoreCliStatus.ALREADY_RUNNING: 2,
    RestoreCliStatus.NEEDS_REBUILD: 1,
    RestoreCliStatus.FAILED: 1,
}


def _confirm_from_backup(
    options: RestoreCommandOptions,
    *,
    yes_flag: bool,
    out: TextIO,
    inp: TextIO,
) -> tuple[bool, str, int]:
    if yes_flag or not needs_from_backup_confirm(options):
        return True, "", 0
    is_tty = getattr(inp, "isatty", None)
    if not callable(is_tty) or not is_tty():
        return (
            False,
            "Pass --yes to replace healthy index.db from .bak in non-interactive mode.",
            _USAGE_ERROR_EXIT_CODE,
        )
    repo_name = repo_label(str(options.workspace_root.resolve()))
    out.write(f"Replace healthy index DB for {repo_name} with .bak snapshot? [y/N]: ")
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


def _render_restore_text(outcome: RestoreCommandOutcome, out: TextIO, err: TextIO) -> int:
    exit_code = _EXIT_CODE_BY_RESTORE_STATUS.get(outcome.status, 1)
    if exit_code != 0 and outcome.status not in {
        RestoreCliStatus.NOT_INDEXED,
        RestoreCliStatus.ALREADY_RUNNING,
    }:
        print(f"Error: {outcome.message}", file=err)
        return exit_code
    repo_name = repo_label(outcome.workspace_root)
    print(f"Magallan Restore — {repo_name}", file=out)
    if outcome.status in {
        RestoreCliStatus.HEALTHY,
        RestoreCliStatus.NOT_INDEXED,
        RestoreCliStatus.ALREADY_RUNNING,
    }:
        print(f"  {outcome.message}", file=out)
        return exit_code
    size_str = format_bytes_human(outcome.db_size_bytes)
    print(f"  Result  : {outcome.message}", file=out)
    print(f"  Storage : {size_str} ({outcome.storage_mode})", file=out)
    print(f"  Elapsed : {outcome.elapsed_seconds:.2f}s", file=out)
    if outcome.status == RestoreCliStatus.RESTORED_BACKUP:
        print("Next: Run 'magallan sync' to catch up any edits since the backup.", file=out)
    return 0


def handle_restore_command(
    args: Sequence[str],
    out: TextIO,
    err: TextIO,
    inp: TextIO | None = None,
) -> int:
    """Execute magallan restore cleanly across terminal and IDEs."""
    parser = argparse.ArgumentParser(prog="magallan restore")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--from-backup", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    options = RestoreCommandOptions(
        workspace_root=Path(parsed.workspace),
        use_local=bool(parsed.local),
        from_backup=bool(parsed.from_backup),
    )
    try:
        confirmed, cancel_msg, cancel_code = _confirm_from_backup(
            options,
            yes_flag=bool(parsed.yes),
            out=out,
            inp=inp if inp is not None else io.StringIO(""),
        )
        if not confirmed:
            out_stream = err if cancel_code == _USAGE_ERROR_EXIT_CODE else out
            print(cancel_msg, file=out_stream)
            return cancel_code
        outcome = restore_workspace(options)
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return _USAGE_ERROR_EXIT_CODE
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return _EXIT_CODE_BY_RESTORE_STATUS.get(outcome.status, 1)
    return _render_restore_text(outcome, out, err)
