"""CLI argument parsing and clean concise/verbose output for magallan init."""

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.adapters.filesystem import InitRunOptions, apply_magallan_init
from magallan.domain.indexing import InitActionOutcome, InitPlanResult
from magallan.errors import ConfigurationError


def repo_label(workspace_root: str) -> str:
    """Return short display folder name for a workspace root path."""
    return Path(workspace_root).name or workspace_root


def print_failed_actions(actions: Sequence[InitActionOutcome], err: TextIO) -> bool:
    """Print failed action entries to stderr and return True if any occurred."""
    has_failure = False
    for action in actions:
        if action.status == "failed":
            has_failure = True
            print(f"  [failed]    {action.label} -> {action.path}", file=err)
            if action.detail:
                print(f"              {action.detail}", file=err)
    return has_failure


def _print_footer_tip(
    result: InitPlanResult,
    *,
    has_editors: bool,
    has_failure: bool,
    out: TextIO,
) -> None:
    if result.dry_run or has_failure:
        return
    if not has_editors:
        print(
            "Tip: Connect any editor with 'magallan init --print' "
            "or 'magallan init --config PATH'.",
            file=out,
        )
    elif not result.index_ready:
        print("Next: Run 'magallan index' first, then reload your AI editor.", file=out)
    else:
        print("Tip: Reload your AI editor window so it connects to Magallan.", file=out)


def _render_verbose_init(result: InitPlanResult, out: TextIO, err: TextIO) -> int:
    repo_name = repo_label(result.workspace_root)
    heading = (
        f"Magallan Init Preview (--dry-run) — {repo_name}"
        if result.dry_run
        else f"Magallan Init Complete — {repo_name}"
    )
    index_line = (
        f"Ready ({result.indexed_files} files indexed)"
        if result.index_ready
        else "Not indexed yet — run 'magallan index' first."
    )
    print(heading, file=out)
    print(f"  Workspace : {result.workspace_root}", file=out)
    print(f"  Command   : {result.command} {' '.join(result.args)}", file=out)
    print(f"  Index     : {index_line}", file=out)
    has_failure = print_failed_actions(result.actions, err)
    connected = [
        act.editor_name
        for act in result.actions
        if act.kind == "mcp" and act.editor_name and act.status != "failed"
    ]
    for action in result.actions:
        if action.status != "failed":
            print(f"  [{action.status}]  {action.label} -> {action.path}", file=out)
    _print_footer_tip(result, has_editors=bool(connected), has_failure=has_failure, out=out)
    return 1 if has_failure else 0


def _render_summary_init(result: InitPlanResult, out: TextIO, err: TextIO) -> int:
    repo_name = repo_label(result.workspace_root)
    index_line = (
        f"Ready ({result.indexed_files} files indexed)"
        if result.index_ready
        else "Not indexed yet — run 'magallan index' first."
    )
    print(f"Magallan Init Complete — {repo_name}", file=out)
    print(f"  Index     : {index_line}", file=out)
    has_failure = print_failed_actions(result.actions, err)
    connected = list(
        dict.fromkeys(
            act.editor_name
            for act in result.actions
            if act.kind == "mcp" and act.editor_name and act.status != "failed"
        )
    )
    editors_text = f"Connected to {', '.join(connected)}" if connected else "Connected to no editor"
    print(f"  Editors   : {editors_text}", file=out)
    ws_root = Path(result.workspace_root)
    project_files = [
        Path(act.path).relative_to(ws_root).as_posix()
        for act in result.actions
        if act.status != "failed" and Path(act.path).is_relative_to(ws_root)
    ]
    if project_files:
        print(f"  Project   : {', '.join(project_files)}", file=out)
    _print_footer_tip(result, has_editors=bool(connected), has_failure=has_failure, out=out)
    return 1 if has_failure else 0


def handle_init_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan init with zero-clutter defaults, --print, --dry-run, and --verbose."""
    parser = argparse.ArgumentParser(prog="magallan init")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--project-only", action="store_true")
    parser.add_argument("--config", dest="config_path", default=None)
    parser.add_argument("--print", action="store_true", dest="print_only")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--no-rules", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    options = InitRunOptions(
        workspace_root=Path(parsed.workspace),
        use_local=bool(parsed.local),
        project_only=bool(parsed.project_only),
        dry_run=bool(parsed.dry_run),
        write_rules=not bool(parsed.no_rules),
        print_only=bool(parsed.print_only),
        custom_config_path=Path(parsed.config_path) if parsed.config_path else None,
    )
    try:
        outcome = apply_magallan_init(options)
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    has_failure = any(action.status == "failed" for action in outcome.actions)
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return 1 if has_failure else 0
    if parsed.print_only:
        print(outcome.mcp_snippet.rstrip("\n"), file=out)
        return 0
    if outcome.dry_run or parsed.verbose:
        return _render_verbose_init(outcome, out, err)
    return _render_summary_init(outcome, out, err)
