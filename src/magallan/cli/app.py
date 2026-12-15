"""Magallan command-line entrypoint routing commands and clean help output."""

import argparse
import sys
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TextIO

from magallan.adapters.mcp import serve_mcp_stdio
from magallan.adapters.storage import resolve_global_indexes_root
from magallan.cli.help_catalog import (
    COMMANDS_BY_NAME,
    render_cli_help,
    suggest_closest_command,
)
from magallan.domain.parsing import supported_languages


def _package_version() -> str:
    try:
        return version("magallan-mcp")
    except PackageNotFoundError:
        return "0.1.0"


def _handle_help(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    target = args[0] if args else None
    text, code = render_cli_help(target)
    stream = out if code == 0 else err
    print(text, file=stream)
    return code


def _handle_version(_args: Sequence[str], out: TextIO, _err: TextIO) -> int:
    indexes_root = resolve_global_indexes_root().as_posix()
    print(
        f"magallan-mcp {_package_version()} | languages={len(supported_languages())} "
        f"| indexes={indexes_root}",
        file=out,
    )
    return 0


def _handle_serve(args: Sequence[str], _out: TextIO, _err: TextIO) -> int:
    parser = argparse.ArgumentParser(prog="magallan serve")
    parser.add_argument("--workspace", default="")
    parser.add_argument("--local", action="store_true")
    parsed = parser.parse_args(list(args))
    root = Path(parsed.workspace) if parsed.workspace else None
    return serve_mcp_stdio(workspace_root=root, local=bool(parsed.local))


_READY_HANDLERS = {
    "version": _handle_version,
    "--version": _handle_version,
    "-v": _handle_version,
    "serve": _handle_serve,
}


def run_cli(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Dispatch Magallan CLI subcommands with plain-English help and safe error codes."""
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    args_list = list(sys.argv[1:] if argv is None else argv)
    if not args_list:
        return _handle_help((), out, err)

    cmd = args_list[0].strip().lower()
    rest = args_list[1:]
    if cmd in {"help", "--help", "-h"}:
        return _handle_help(rest, out, err)
    if cmd in COMMANDS_BY_NAME and any(arg in {"--help", "-h"} for arg in rest):
        return _handle_help((cmd,), out, err)

    handler = _READY_HANDLERS.get(cmd)
    if handler is not None:
        return handler(rest, out, err)

    spec = COMMANDS_BY_NAME.get(cmd)
    if spec is not None:
        print(
            f"'magallan {spec.name}' ({spec.status}) is planned next. "
            f"Currently available: help, version, serve. Run 'magallan help'.",
            file=err,
        )
        return 2
    hint = suggest_closest_command(cmd)
    suggestion = f" Did you mean '{hint}'?" if hint else ""
    print(f"Unknown command '{args_list[0]}'.{suggestion} Run 'magallan help'.", file=err)
    return 2
