"""CLI argument parsing and clean concise/verbose output for magallan uninit."""

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.adapters.filesystem import UninitRunOptions, apply_magallan_uninit
from magallan.cli._init_cmd import print_failed_actions, repo_label
from magallan.domain.indexing import UninitPlanResult
from magallan.errors import ConfigurationError


def _render_uninit_verbose(outcome: UninitPlanResult, out: TextIO, err: TextIO) -> int:
    repo_name = repo_label(outcome.workspace_root)
    scope_tag = "All" if outcome.include_all else repo_name
    heading = (
        f"Magallan Uninit Preview (--dry-run) — {scope_tag}"
        if outcome.dry_run
        else f"Magallan Uninit Complete — {scope_tag}"
    )
    print(heading, file=out)
    print(f"  Workspace : {outcome.workspace_root}", file=out)
    if outcome.disconnected_workspaces:
        names = ", ".join(Path(saved).name or saved for saved in outcome.disconnected_workspaces)
        print(f"  Codebases : {names}", file=out)
    has_failure = print_failed_actions(outcome.actions, err)
    for action in outcome.actions:
        if action.status != "failed":
            print(f"  [{action.status}]  {action.label} -> {action.path}", file=out)
    if outcome.remaining_workspaces and not has_failure:
        rem = len(outcome.remaining_workspaces)
        print(
            f"Note: {rem} other codebase(s) remain connected; run 'magallan uninit --all' "
            "to disconnect all.",
            file=out,
        )
    return 1 if has_failure else 0


def _render_uninit_summary(outcome: UninitPlanResult, out: TextIO, err: TextIO) -> int:
    repo_name = repo_label(outcome.workspace_root)
    if not outcome.actions and not outcome.disconnected_workspaces:
        print(f"Nothing to disconnect — Magallan is not connected in {repo_name}.", file=out)
        return 0
    heading = (
        "Magallan Uninit Complete (All)"
        if outcome.include_all
        else f"Magallan Uninit Complete — {repo_name}"
    )
    print(heading, file=out)
    has_failure = print_failed_actions(outcome.actions, err)
    if outcome.include_all and outcome.disconnected_workspaces:
        names = ", ".join(Path(saved).name or saved for saved in outcome.disconnected_workspaces)
        print(
            f"  Codebases : Disconnected {len(outcome.disconnected_workspaces)} ({names})",
            file=out,
        )
    elif not outcome.include_all:
        rem = len(outcome.remaining_workspaces)
        rem_note = (
            f" ({rem} other codebase still connected)"
            if rem == 1
            else (f" ({rem} other codebases still connected)" if rem > 1 else "")
        )
        print(f"  Status    : Disconnected {repo_name}{rem_note}", file=out)
    editors = list(
        dict.fromkeys(
            act.editor_name
            for act in outcome.actions
            if act.kind == "mcp" and act.editor_name and act.status != "failed"
        )
    )
    if editors:
        print(f"  Editors   : Disconnected {', '.join(editors)}", file=out)
    if outcome.remaining_workspaces and not has_failure:
        print("Tip: Run 'magallan uninit --all' to disconnect all codebases and editors.", file=out)
    elif editors and not has_failure:
        print("Reload your AI editor if it is currently open.", file=out)
    return 1 if has_failure else 0


def handle_uninit_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan uninit per codebase (default) or across all codebases (--all)."""
    parser = argparse.ArgumentParser(prog="magallan uninit")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--all", "--global", action="store_true", dest="include_all")
    parser.add_argument("--config", dest="config_path", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    options = UninitRunOptions(
        workspace_root=Path(parsed.workspace),
        include_all=bool(parsed.include_all),
        dry_run=bool(parsed.dry_run),
        custom_config_path=Path(parsed.config_path) if parsed.config_path else None,
    )
    try:
        outcome = apply_magallan_uninit(options)
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    has_failure = any(act.status == "failed" for act in outcome.actions)
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return 1 if has_failure else 0
    if outcome.dry_run or parsed.verbose:
        return _render_uninit_verbose(outcome, out, err)
    return _render_uninit_summary(outcome, out, err)
