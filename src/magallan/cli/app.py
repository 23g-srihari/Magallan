"""Magallan command-line entrypoint routing commands and clean help output."""

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TextIO

from magallan.adapters.mcp import serve_mcp_stdio
from magallan.adapters.storage import (
    find_prunable_workspaces,
    list_stored_workspaces,
    prune_stored_workspaces,
    read_workspace_config_snapshot,
    resolve_global_indexes_root,
)
from magallan.cli._backup_cmd import handle_backup_command
from magallan.cli._compact_cmd import handle_compact_command
from magallan.cli._doctor_cmd import handle_doctor_command
from magallan.cli._index_cmd import handle_index_command
from magallan.cli._init_cmd import handle_init_command
from magallan.cli._pause_cmd import handle_pause_command
from magallan.cli._rebuild_cmd import handle_rebuild_command
from magallan.cli._remove_cmd import handle_remove_command
from magallan.cli._restore_cmd import handle_restore_command
from magallan.cli._resume_cmd import handle_resume_command
from magallan.cli._status_cmd import handle_status_command
from magallan.cli._sync_cmd import handle_sync_command
from magallan.cli._uninit_cmd import handle_uninit_command
from magallan.cli._watch_cmd import handle_watch_command
from magallan.cli._zoom_cmd import handle_overview_command
from magallan.cli.help_catalog import (
    COMMANDS_BY_NAME,
    render_cli_help,
    suggest_closest_command,
)
from magallan.domain.indexing import (
    PruneWorkspacesResult,
    WorkspaceConfigSnapshot,
    WorkspaceEntryStatus,
    format_bytes_human,
)
from magallan.domain.parsing import supported_languages
from magallan.errors import ConfigurationError


@dataclass(frozen=True, slots=True)
class _CliIo:
    out: TextIO
    err: TextIO
    inp: TextIO


def _package_version() -> str:
    try:
        return version("magallan-mcp")
    except PackageNotFoundError:
        return "0.1.0"


def _handle_help(args: Sequence[str], io_ctx: _CliIo) -> int:
    target = args[0] if args else None
    text, code = render_cli_help(target)
    stream = io_ctx.out if code == 0 else io_ctx.err
    print(text, file=stream)
    return code


def _handle_version(_args: Sequence[str], io_ctx: _CliIo) -> int:
    indexes_root = resolve_global_indexes_root().as_posix()
    print(
        f"magallan-mcp {_package_version()} | languages={len(supported_languages())} "
        f"| indexes={indexes_root}",
        file=io_ctx.out,
    )
    return 0


def _handle_serve(args: Sequence[str], _io_ctx: _CliIo) -> int:
    parser = argparse.ArgumentParser(prog="magallan serve")
    parser.add_argument("--workspace", default="")
    parser.add_argument("--local", action="store_true")
    parsed = parser.parse_args(list(args))
    root = Path(parsed.workspace) if parsed.workspace else None
    return serve_mcp_stdio(workspace_root=root, local=bool(parsed.local))


def _handle_workspaces(args: Sequence[str], io_ctx: _CliIo) -> int:
    parser = argparse.ArgumentParser(prog="magallan workspaces")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))
    entries = list_stored_workspaces()
    if parsed.as_json:
        payload = [entry.model_dump(mode="json") for entry in entries]
        print(json.dumps(payload, indent=2), file=io_ctx.out)
        return 0
    indexes_root = resolve_global_indexes_root().as_posix()
    if not entries:
        print(f"No indexed repositories found in {indexes_root}.", file=io_ctx.out)
        return 0
    print(f"Indexed repositories in {indexes_root}:", file=io_ctx.out)
    total_bytes, needs_prune = 0, False
    for entry in entries:
        total_bytes += entry.size_bytes
        needs_prune = needs_prune or entry.status in {
            WorkspaceEntryStatus.MISSING_REPO,
            WorkspaceEntryStatus.ORPHAN,
        }
        repo_label = (
            Path(entry.workspace_root).name if entry.workspace_root != "<unknown>" else "<unknown>"
        )
        size_label = format_bytes_human(entry.size_bytes)
        print(
            f"  {repo_label:<18} {entry.total_files:>5} files  {entry.total_symbols:>6} symbols  "
            f"{entry.mode_label:<8} {size_label:>8}  [{entry.status.value}]  "
            f"{entry.workspace_root}",
            file=io_ctx.out,
        )
    print(f"Total: {len(entries)} workspace(s), {format_bytes_human(total_bytes)}", file=io_ctx.out)
    if needs_prune:
        print(
            "Tip: Run 'magallan prune --dry-run' to clean up missing-repo/orphan entries.",
            file=io_ctx.out,
        )
    return 0


def _confirm_prune(count: int, total_bytes: int, io_ctx: _CliIo) -> tuple[bool, int]:
    is_tty = bool(getattr(io_ctx.inp, "isatty", lambda: False)())
    if not is_tty:
        print(
            "Refusing to prune without confirmation in non-interactive mode. "
            "Pass --yes to confirm or --dry-run to preview.",
            file=io_ctx.err,
        )
        return False, 2
    io_ctx.out.write(
        f"Remove {count} stale index(es) and free {format_bytes_human(total_bytes)}? [y/N]: "
    )
    io_ctx.out.flush()
    try:
        raw_line = io_ctx.inp.readline()
    except KeyboardInterrupt:
        print("\nCancelled.", file=io_ctx.err)
        return False, 130
    except EOFError:
        print("Cancelled.", file=io_ctx.out)
        return False, 0
    if raw_line == "":
        print("\nCancelled.", file=io_ctx.out)
        return False, 0
    answer = raw_line.strip().lower()
    if answer in {"y", "yes"}:
        return True, 0
    print("Cancelled.", file=io_ctx.out)
    return False, 0


def _render_prune_outcome(
    outcome: PruneWorkspacesResult,
    *,
    as_json: bool,
    io_ctx: _CliIo,
) -> int:
    if as_json:
        print(outcome.model_dump_json(indent=2), file=io_ctx.out)
        return 1 if outcome.failed else 0
    if outcome.dry_run:
        print(
            f"Dry run — {len(outcome.candidates)} stale workspace(s) would be removed:",
            file=io_ctx.out,
        )
        for entry in outcome.candidates:
            print(
                f"  {entry.folder_key}  {format_bytes_human(entry.size_bytes):>8}  "
                f"[{entry.status.value}]  {entry.workspace_root}",
                file=io_ctx.out,
            )
        print(f"Would free {format_bytes_human(outcome.freed_bytes)}.", file=io_ctx.out)
        return 0
    freed_label = format_bytes_human(outcome.freed_bytes)
    print(
        f"Removed {len(outcome.removed)} stale workspace(s), freed {freed_label}.",
        file=io_ctx.out,
    )
    for folder_key, err_msg in outcome.failed:
        print(f"Failed removing {folder_key}: {err_msg}", file=io_ctx.err)
    return 1 if outcome.failed else 0


def _handle_prune(args: Sequence[str], io_ctx: _CliIo) -> int:
    parser = argparse.ArgumentParser(prog="magallan prune")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    candidates = find_prunable_workspaces()
    if not candidates:
        if parsed.as_json:
            print(
                json.dumps({"candidates": [], "removed": [], "failed": [], "freed_bytes": 0}),
                file=io_ctx.out,
            )
        else:
            print("No stale workspaces to prune.", file=io_ctx.out)
        return 0

    total_bytes = sum(entry.size_bytes for entry in candidates)
    if not parsed.dry_run and not parsed.yes:
        proceed, cancel_code = _confirm_prune(len(candidates), total_bytes, io_ctx)
        if not proceed:
            return cancel_code

    outcome = prune_stored_workspaces(dry_run=bool(parsed.dry_run))
    return _render_prune_outcome(outcome, as_json=bool(parsed.as_json), io_ctx=io_ctx)


def _render_config_snapshot(snap: WorkspaceConfigSnapshot, io_ctx: _CliIo) -> int:
    mode_text = "Local (.magallan/)" if snap.storage_mode == "local" else "Global AppData"
    db_state = "exists" if snap.db_exists else "not created yet"
    ignore_text = "present (.magallanignore)" if snap.has_magallanignore else "none"
    cores_text = (
        str(snap.detected_cpu_cores)
        if snap.detected_cpu_cores is not None
        else "unknown (2-core safe baseline)"
    )
    gpu_text = ", ".join(snap.gpu_providers) if snap.gpu_providers else "none detected"
    override_note = " (MAGALLAN_DATA_DIR)" if snap.data_dir_overridden else ""
    lines = [
        "Workspace & Storage",
        f"  Repo Path       : {snap.workspace_root}",
        f"  Storage Mode    : {mode_text}",
        f"  Folder Key      : {snap.folder_key}",
    ]
    if snap.storage_mode != "local":
        lines.append(f"  Indexes Root    : {snap.indexes_root}{override_note}")
    lines.extend(
        [
            f"  Database Path   : {snap.db_path} ({db_state})",
            f"  Ignore File     : {ignore_text}",
            "",
            "CPU, GPU & Worker Threads (auto-tuned)",
            f"  Logical Cores   : {cores_text}",
            f"  Fast Workers    : {snap.fast_workers}",
            f"  Smart CPU       : {snap.smart_cpu_threads} threads "
            f"(burst up to {snap.smart_burst_threads})",
            f"  GPU Hardware    : {gpu_text}",
        ]
    )
    print("\n".join(lines), file=io_ctx.out)
    return 0


def _handle_config(args: Sequence[str], io_ctx: _CliIo) -> int:
    parser = argparse.ArgumentParser(prog="magallan config")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    try:
        snap = read_workspace_config_snapshot(Path(parsed.workspace), use_local=bool(parsed.local))
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=io_ctx.err)
        return 2
    if parsed.as_json:
        print(snap.model_dump_json(indent=2), file=io_ctx.out)
        return 0
    return _render_config_snapshot(snap, io_ctx)


_READY_HANDLERS: dict[str, Callable[[Sequence[str], _CliIo], int]] = {
    "version": _handle_version,
    "--version": _handle_version,
    "-v": _handle_version,
    "init": lambda args, io_ctx: handle_init_command(args, io_ctx.out, io_ctx.err),
    "uninit": lambda args, io_ctx: handle_uninit_command(args, io_ctx.out, io_ctx.err),
    "workspaces": _handle_workspaces,
    "prune": _handle_prune,
    "remove": lambda args, io_ctx: handle_remove_command(args, io_ctx.out, io_ctx.err, io_ctx.inp),
    "config": _handle_config,
    "index": lambda args, io_ctx: handle_index_command(args, io_ctx.out, io_ctx.err, io_ctx.inp),
    "sync": lambda args, io_ctx: handle_sync_command(args, io_ctx.out, io_ctx.err),
    "watch": lambda args, io_ctx: handle_watch_command(args, io_ctx.out, io_ctx.err),
    "pause": lambda args, io_ctx: handle_pause_command(args, io_ctx.out, io_ctx.err),
    "resume": lambda args, io_ctx: handle_resume_command(args, io_ctx.out, io_ctx.err),
    "rebuild": lambda args, io_ctx: handle_rebuild_command(
        args, io_ctx.out, io_ctx.err, io_ctx.inp
    ),
    "compact": lambda args, io_ctx: handle_compact_command(args, io_ctx.out, io_ctx.err),
    "backup": lambda args, io_ctx: handle_backup_command(args, io_ctx.out, io_ctx.err, io_ctx.inp),
    "restore": lambda args, io_ctx: handle_restore_command(
        args, io_ctx.out, io_ctx.err, io_ctx.inp
    ),
    "status": lambda args, io_ctx: handle_status_command(args, io_ctx.out, io_ctx.err),
    "doctor": lambda args, io_ctx: handle_doctor_command(args, io_ctx.out, io_ctx.err),
    "overview": lambda args, io_ctx: handle_overview_command(args, io_ctx.out, io_ctx.err),
    "serve": _handle_serve,
}


def _dispatch_cli(args_list: list[str], io_ctx: _CliIo) -> int:
    if not args_list:
        return _handle_help((), io_ctx)

    cmd = args_list[0].strip().lower()
    rest = args_list[1:]
    if cmd in {"help", "--help", "-h"}:
        return _handle_help(rest, io_ctx)
    if cmd in COMMANDS_BY_NAME and any(arg in {"--help", "-h"} for arg in rest):
        return _handle_help((cmd,), io_ctx)

    handler = _READY_HANDLERS.get(cmd)
    if handler is not None:
        return handler(rest, io_ctx)

    spec = COMMANDS_BY_NAME.get(cmd)
    if spec is not None:
        print(
            f"Unknown or unavailable command 'magallan {spec.name}'. Run 'magallan help'.",
            file=io_ctx.err,
        )
        return 2
    hint = suggest_closest_command(cmd)
    suggestion = f" Did you mean '{hint}'?" if hint else ""
    print(f"Unknown command '{args_list[0]}'.{suggestion} Run 'magallan help'.", file=io_ctx.err)
    return 2


def run_cli(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    stdin: TextIO | None = None,
) -> int:
    """Dispatch Magallan CLI subcommands with plain-English help and safe error codes."""
    io_ctx = _CliIo(out=stdout or sys.stdout, err=stderr or sys.stderr, inp=stdin or sys.stdin)
    args_list = list(sys.argv[1:] if argv is None else argv)
    try:
        return _dispatch_cli(args_list, io_ctx)
    except KeyboardInterrupt:
        print("\nCancelled.", file=io_ctx.err)
        return 130
    except BrokenPipeError:
        return 0
