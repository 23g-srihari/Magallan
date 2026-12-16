"""CLI handler for magallan backup create/delete snapshots and JSON output."""

import argparse
import io
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.app.backup_command import (
    BackupCommandOptions,
    backup_workspace,
    delete_workspace_backup,
    inspect_backup_target,
)
from magallan.cli._init_cmd import repo_label
from magallan.domain.indexing import BackupCliStatus, BackupCommandOutcome, format_bytes_human
from magallan.errors import ConfigurationError

_USAGE_ERROR_EXIT_CODE = 2
_EXIT_CODE_BY_BACKUP_STATUS: dict[BackupCliStatus, int] = {
    BackupCliStatus.BACKED_UP: 0,
    BackupCliStatus.DELETED: 0,
    BackupCliStatus.NO_BACKUP: 0,
    BackupCliStatus.NOT_INDEXED: 2,
    BackupCliStatus.ALREADY_RUNNING: 2,
    BackupCliStatus.CORRUPT_DB: 1,
    BackupCliStatus.FAILED: 1,
}


def _confirm_delete_backup(
    options: BackupCommandOptions,
    *,
    yes_flag: bool,
    out: TextIO,
    inp: TextIO,
) -> tuple[bool, str, int]:
    exists, size_bytes, db_warn, _bak_path = inspect_backup_target(options)
    if not exists or yes_flag:
        return True, "", 0
    is_tty = getattr(inp, "isatty", None)
    if not callable(is_tty) or not is_tty():
        return False, "Pass --yes to confirm deleting backup snapshot in non-interactive mode.", 2
    warn_prefix = (
        "Warning: index.db is damaged or missing — deleting .bak removes your recovery copy.\n"
        if db_warn
        else ""
    )
    size_str = format_bytes_human(size_bytes)
    out.write(f"{warn_prefix}Delete backup snapshot ({size_str})? [y/N]: ")
    out.flush()
    try:
        raw_line = inp.readline()
    except KeyboardInterrupt:
        out.write("\n")
        out.flush()
        return False, "Cancelled — existing backup untouched.", 130
    except EOFError:
        out.write("\n")
        out.flush()
        return False, "Cancelled — existing backup untouched.", 0
    if raw_line.strip().lower() in {"y", "yes"}:
        return True, "", 0
    return False, "Cancelled — existing backup untouched.", 0


def _render_backup_text(outcome: BackupCommandOutcome, out: TextIO, err: TextIO) -> int:
    exit_code = _EXIT_CODE_BY_BACKUP_STATUS.get(outcome.status, 1)
    if exit_code != 0 and outcome.status not in {
        BackupCliStatus.NOT_INDEXED,
        BackupCliStatus.ALREADY_RUNNING,
    }:
        print(f"Error: {outcome.message}", file=err)
        return exit_code
    repo_name = repo_label(outcome.workspace_root)
    print(f"Magallan Backup — {repo_name}", file=out)
    if outcome.status == BackupCliStatus.DELETED:
        freed_str = format_bytes_human(outcome.backup_bytes)
        print(f"  Snapshot: Deleted .bak (freed {freed_str}, {outcome.storage_mode})", file=out)
        print(f"  Path    : {outcome.backup_path}", file=out)
        return 0
    if outcome.status != BackupCliStatus.BACKED_UP:
        print(f"  {outcome.message}", file=out)
        return exit_code
    size_str = format_bytes_human(outcome.backup_bytes)
    action_label = "Replaced" if outcome.replaced_existing else "Created"
    print(
        f"  Snapshot: {action_label} verified .bak ({size_str}, {outcome.storage_mode})", file=out
    )
    print(f"  Path    : {outcome.backup_path}", file=out)
    print(f"  Elapsed : {outcome.elapsed_seconds:.2f}s", file=out)
    return 0


def handle_backup_command(
    args: Sequence[str],
    out: TextIO,
    err: TextIO,
    inp: TextIO | None = None,
) -> int:
    """Execute magallan backup create or --delete cleanly across terminal and IDEs."""
    parser = argparse.ArgumentParser(prog="magallan backup")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--delete", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    options = BackupCommandOptions(
        workspace_root=Path(parsed.workspace), use_local=bool(parsed.local)
    )
    try:
        if parsed.delete:
            confirmed, cancel_msg, cancel_code = _confirm_delete_backup(
                options,
                yes_flag=bool(parsed.yes),
                out=out,
                inp=inp if inp is not None else io.StringIO(""),
            )
            if not confirmed:
                out_stream = err if cancel_code == _USAGE_ERROR_EXIT_CODE else out
                print(cancel_msg, file=out_stream)
                return cancel_code
            outcome = delete_workspace_backup(options)
        else:
            outcome = backup_workspace(options)
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return _EXIT_CODE_BY_BACKUP_STATUS.get(outcome.status, 1)
    return _render_backup_text(outcome, out, err)
