"""CLI handlers for Code Exploration & Search Zoom commands."""

import argparse
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from magallan.app._zoom_cli import (
    ZoomCliOptions,
    ZoomCliOutcome,
    ZoomCliStatus,
    run_overview_cli,
    run_service_cli,
)
from magallan.app._zoom_cli_details import run_impact_cli, run_outline_cli, run_show_cli
from magallan.app._zoom_cli_search import run_changes_cli, run_search_cli, run_where_cli
from magallan.cli._init_cmd import repo_label
from magallan.errors import ConfigurationError

_EXIT_CODE_BY_ZOOM_STATUS: dict[ZoomCliStatus, int] = {
    ZoomCliStatus.OK: 0,
    ZoomCliStatus.EMPTY: 0,
    ZoomCliStatus.NOT_INDEXED: 2,
    ZoomCliStatus.NOT_FOUND: 2,
    ZoomCliStatus.CORRUPT_DB: 1,
    ZoomCliStatus.FAILED: 1,
}


def _render_zoom_text(outcome: ZoomCliOutcome, out: TextIO, err: TextIO) -> int:
    exit_code = _EXIT_CODE_BY_ZOOM_STATUS.get(outcome.status, 1)
    if exit_code != 0 and outcome.status != ZoomCliStatus.NOT_INDEXED:
        print(f"Error: {outcome.message}", file=err)
        return exit_code
    if outcome.status != ZoomCliStatus.OK:
        repo_name = repo_label(outcome.workspace_root)
        print(f"Magallan {outcome.command.title()} — {repo_name}", file=out)
        print(f"  {outcome.message}", file=out)
        return exit_code
    print(outcome.rendered_text, file=out)
    return 0


def _run_zoom_cli_command(
    prog: str,
    args: Sequence[str],
    runner: Callable[[ZoomCliOptions], ZoomCliOutcome],
    streams: tuple[TextIO, TextIO],
    extra_flags: frozenset[str] = frozenset(),
) -> int:
    out, err = streams
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("target", nargs="*", default=[])
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--max-tokens", type=int, default=None)
    if "graph" in extra_flags:
        parser.add_argument("--direction", default="both")
        parser.add_argument("--depth", type=int, default=2)
    if "explain" in extra_flags:
        parser.add_argument("--explain", action="store_true")
    if "limit" in extra_flags or "explain" in extra_flags:
        parser.add_argument("--limit", type=int, default=None)
    if "last_commit" in extra_flags:
        parser.add_argument("--last-commit", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    query = " ".join(parsed.target).strip()
    options = ZoomCliOptions(
        workspace_root=Path(parsed.workspace),
        target_or_query=query,
        use_local=bool(parsed.local),
        max_tokens=parsed.max_tokens,
        direction=getattr(parsed, "direction", "both"),
        depth=getattr(parsed, "depth", 2),
        explain=bool(getattr(parsed, "explain", False)),
        limit=getattr(parsed, "limit", None),
        last_commit=bool(getattr(parsed, "last_commit", False)),
    )
    try:
        outcome = runner(options)
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return _EXIT_CODE_BY_ZOOM_STATUS.get(outcome.status, 1)
    return _render_zoom_text(outcome, out, err)


def handle_overview_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan overview [QUERY] within strict token budget."""
    return _run_zoom_cli_command("magallan overview", args, run_overview_cli, (out, err))


def handle_service_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan service <path_or_prompt> within strict token budget."""
    return _run_zoom_cli_command("magallan service", args, run_service_cli, (out, err))


def handle_outline_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan outline <file_or_prompt> within strict token budget."""
    return _run_zoom_cli_command("magallan outline", args, run_outline_cli, (out, err))


def handle_impact_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan impact <target_or_prompt> within strict token budget."""
    return _run_zoom_cli_command(
        "magallan impact", args, run_impact_cli, (out, err), extra_flags=frozenset({"graph"})
    )


def handle_show_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan show <name_or_prompt> within strict token budget."""
    return _run_zoom_cli_command("magallan show", args, run_show_cli, (out, err))


def handle_search_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan search <query> within strict token budget."""
    return _run_zoom_cli_command(
        "magallan search",
        args,
        run_search_cli,
        (out, err),
        extra_flags=frozenset({"explain", "limit"}),
    )


def handle_where_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan where <exact_text> within strict token budget."""
    return _run_zoom_cli_command(
        "magallan where",
        args,
        run_where_cli,
        (out, err),
        extra_flags=frozenset({"limit"}),
    )


def handle_changes_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan changes [since] within strict token budget."""
    return _run_zoom_cli_command(
        "magallan changes",
        args,
        run_changes_cli,
        (out, err),
        extra_flags=frozenset({"last_commit"}),
    )


ZOOM_COMMAND_HANDLERS: dict[str, Callable[[Sequence[str], TextIO, TextIO], int]] = {
    "overview": handle_overview_command,
    "service": handle_service_command,
    "outline": handle_outline_command,
    "impact": handle_impact_command,
    "show": handle_show_command,
    "search": handle_search_command,
    "where": handle_where_command,
    "changes": handle_changes_command,
}
