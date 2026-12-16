"""CLI handler for magallan resume with live progress, Ctrl+C re-pause, and JSON output."""

import argparse
import signal
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.app.resume_command import ResumeCommandOptions, resume_workspace
from magallan.cli._index_cmd import _make_progress_printer
from magallan.cli._init_cmd import repo_label
from magallan.domain.indexing import ResumeCliStatus, ResumeCommandOutcome, format_bytes_human
from magallan.errors import ConfigurationError

_EXIT_CODE_BY_RESUME_STATUS: dict[ResumeCliStatus, int] = {
    ResumeCliStatus.RESUMED: 0,
    ResumeCliStatus.ALREADY_COMPLETE: 0,
    ResumeCliStatus.PAUSED: 0,
    ResumeCliStatus.NOT_INDEXED: 2,
    ResumeCliStatus.ALREADY_RUNNING: 2,
    ResumeCliStatus.MODE_LOCKED: 2,
    ResumeCliStatus.CORRUPT_DB: 1,
    ResumeCliStatus.FAILED: 1,
}


def _render_resume_text(outcome: ResumeCommandOutcome, out: TextIO, err: TextIO) -> int:
    exit_code = _EXIT_CODE_BY_RESUME_STATUS.get(outcome.status, 1)
    if exit_code != 0 and outcome.status not in {
        ResumeCliStatus.NOT_INDEXED,
        ResumeCliStatus.ALREADY_RUNNING,
    }:
        print(f"Error: {outcome.message}", file=err)
        for diag in outcome.diagnostics:
            if diag and diag != outcome.message:
                print(f"  {diag}", file=err)
        return exit_code
    repo_name = repo_label(outcome.workspace_root)
    if outcome.status != ResumeCliStatus.RESUMED:
        print(f"Magallan Resume — {repo_name}", file=out)
        print(f"  {outcome.message}", file=out)
        return exit_code
    print(f"Magallan Resume Complete — {repo_name}", file=out)
    print(f"  Mode    : {outcome.mode.title()}", file=out)
    print(
        f"  Files   : {outcome.total_files} total ({outcome.parsed_files} updated, "
        f"{outcome.deleted_files} deleted)",
        file=out,
    )
    if outcome.embedded_symbols > 0:
        tag = f" ({outcome.provider_used})" if outcome.provider_used else ""
        print(f"  Vectors : {outcome.embedded_symbols} AI vectors{tag}", file=out)
    print(
        f"  DB Size : {format_bytes_human(outcome.db_size_bytes)} ({outcome.storage_mode})",
        file=out,
    )
    print(f"  Elapsed : {outcome.elapsed_seconds:.2f}s", file=out)
    return 0


def _run_resume_with_interrupt_guard(
    options: ResumeCommandOptions,
    out: TextIO,
) -> ResumeCommandOutcome:
    paused_state = {"flag": False}

    def _on_sigint(_signum: int, _frame: object) -> None:
        paused_state["flag"] = True
        if options.on_progress is not None:
            out.write("\nPausing cleanly after current batch...\n")
            out.flush()

    prev_handler = None
    try:
        prev_handler = signal.signal(signal.SIGINT, _on_sigint)
    except ValueError:
        prev_handler = None
    scoped = ResumeCommandOptions(
        workspace_root=options.workspace_root,
        requested_mode=options.requested_mode,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        deps_factory=options.deps_factory,
        on_progress=options.on_progress,
        pause_requested=lambda: paused_state["flag"],
        home_dir=options.home_dir,
    )
    try:
        outcome = resume_workspace(scoped)
    finally:
        if prev_handler is not None:
            signal.signal(signal.SIGINT, prev_handler)
    if options.on_progress is not None and outcome.status == ResumeCliStatus.RESUMED:
        out.write("\n")
        out.flush()
    return outcome


def handle_resume_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan resume safely from a paused, crashed, or stopped checkpoint."""
    parser = argparse.ArgumentParser(prog="magallan resume")
    parser.add_argument("--mode", default=None)
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    options = ResumeCommandOptions(
        workspace_root=Path(parsed.workspace),
        requested_mode=parsed.mode,
        use_local=bool(parsed.local),
        on_progress=_make_progress_printer(out, quiet=bool(parsed.as_json or parsed.quiet)),
    )
    try:
        outcome = _run_resume_with_interrupt_guard(options, out)
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return _EXIT_CODE_BY_RESUME_STATUS.get(outcome.status, 1)
    return _render_resume_text(outcome, out, err)
