"""Magallan command-line entrypoint routing commands and clean help output."""

import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TextIO

from magallan.adapters.mcp import serve_mcp_stdio
from magallan.adapters.storage import resolve_global_indexes_root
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
from magallan.cli._workspaces_cmd import (
    handle_config_command,
    handle_prune_command,
    handle_workspaces_command,
)
from magallan.cli._zoom_cmd import ZOOM_COMMAND_HANDLERS
from magallan.cli._zoom_router import try_route_zoom_prompt
from magallan.cli.help_catalog import (
    COMMANDS_BY_NAME,
    render_cli_help,
    suggest_closest_command,
)
from magallan.domain.parsing import supported_languages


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


def _wrap_zoom_handler(
    handler: Callable[[Sequence[str], TextIO, TextIO], int],
) -> Callable[[Sequence[str], _CliIo], int]:
    return lambda args, io_ctx: handler(args, io_ctx.out, io_ctx.err)


_READY_HANDLERS: dict[str, Callable[[Sequence[str], _CliIo], int]] = {
    "version": _handle_version,
    "--version": _handle_version,
    "-v": _handle_version,
    "init": lambda args, io_ctx: handle_init_command(args, io_ctx.out, io_ctx.err),
    "uninit": lambda args, io_ctx: handle_uninit_command(args, io_ctx.out, io_ctx.err),
    "workspaces": lambda args, io_ctx: handle_workspaces_command(args, io_ctx.out),
    "prune": lambda args, io_ctx: handle_prune_command(args, io_ctx.out, io_ctx.err, io_ctx.inp),
    "remove": lambda args, io_ctx: handle_remove_command(args, io_ctx.out, io_ctx.err, io_ctx.inp),
    "config": lambda args, io_ctx: handle_config_command(args, io_ctx.out, io_ctx.err),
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
    **{name: _wrap_zoom_handler(handler) for name, handler in ZOOM_COMMAND_HANDLERS.items()},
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
    routed_code = try_route_zoom_prompt(args_list, ZOOM_COMMAND_HANDLERS, (io_ctx.out, io_ctx.err))
    if routed_code is None:
        hint = suggest_closest_command(cmd)
        suggestion = f" Did you mean '{hint}'?" if hint else ""
        print(
            f"Unknown command '{args_list[0]}'.{suggestion} Run 'magallan help'.", file=io_ctx.err
        )
        routed_code = 2
    return routed_code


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
