"""CLI handler for magallan rebuild with confirmation, interactive mode chooser, and Ctrl+C."""

import argparse
import signal
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.app.index_command import format_cli_mode_name, normalize_cli_mode
from magallan.app.rebuild_command import (
    RebuildCommandOptions,
    execute_workspace_rebuild,
    plan_workspace_rebuild,
)
from magallan.cli._index_cmd import _make_progress_printer
from magallan.cli._init_cmd import repo_label
from magallan.domain.indexing import (
    IndexCommandPlan,
    RebuildCliStatus,
    RebuildCommandOutcome,
    format_bytes_human,
    format_fast_smart_choice_prompt,
)
from magallan.errors import ConfigurationError

_EXIT_CODE_BY_REBUILD_STATUS: dict[RebuildCliStatus, int] = {
    RebuildCliStatus.REBUILT: 0,
    RebuildCliStatus.EMPTY_REPO: 0,
    RebuildCliStatus.PAUSED: 0,
    RebuildCliStatus.CANCELLED: 0,
    RebuildCliStatus.ALREADY_RUNNING: 2,
    RebuildCliStatus.FAILED: 1,
}


def _confirm_rebuild(
    plan: IndexCommandPlan,
    *,
    yes_flag: bool,
    out: TextIO,
    inp: TextIO,
) -> tuple[bool, str, int]:
    if yes_flag or plan.estimate.total_files == 0 or not Path(plan.db_path).exists():
        return True, "", 0
    is_tty = getattr(inp, "isatty", None)
    if not callable(is_tty) or not is_tty():
        return False, "Pass --yes to confirm rebuilding existing index in non-interactive mode.", 2
    repo_name = repo_label(plan.workspace_root)
    out.write(f"Replace existing index DB for {repo_name} from scratch? [y/N]: ")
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


def _pick_rebuild_mode(
    plan: IndexCommandPlan,
    *,
    raw_mode: str | None,
    yes_flag: bool,
    out: TextIO,
    inp: TextIO,
) -> tuple[str | None, str, int]:
    if raw_mode is not None:
        return format_cli_mode_name(normalize_cli_mode(raw_mode)), "", 0
    default_mode = "smart" if plan.existing_mode == "smart" else "fast"
    default_num = "2" if default_mode == "smart" else "1"
    if plan.estimate.total_files == 0 or yes_flag:
        return default_mode, "", 0
    is_tty = getattr(inp, "isatty", None)
    if not callable(is_tty) or not is_tty():
        return (
            None,
            "No mode selected. Pass --mode fast or --mode smart (or --yes to keep current mode).",
            2,
        )
    print(format_fast_smart_choice_prompt(plan.estimate), file=out)
    out.write(f"Choose mode [1=Fast, 2=Smart] (default {default_num}): ")
    out.flush()
    try:
        raw_line = inp.readline()
    except (KeyboardInterrupt, EOFError) as exc:
        out.write("\n")
        out.flush()
        code = 130 if isinstance(exc, KeyboardInterrupt) else 0
        return None, "Cancelled — existing index untouched.", code
    if raw_line == "" or raw_line.strip().lower() in {"q", "quit", "cancel", "exit"}:
        return None, "Cancelled — existing index untouched.", 0
    choice_map = {
        "": default_mode,
        "1": "fast",
        "fast": "fast",
        "2": "smart",
        "smart": "smart",
    }
    picked = choice_map.get(raw_line.strip().lower())
    msg = (
        ""
        if picked is not None
        else f"Invalid choice {raw_line.strip()!r}. Enter 1 (fast), 2 (smart), or q."
    )
    return picked, msg, (0 if picked is not None else 2)


def _render_rebuild_text(outcome: RebuildCommandOutcome, out: TextIO, err: TextIO) -> int:
    exit_code = _EXIT_CODE_BY_REBUILD_STATUS.get(outcome.status, 1)
    if exit_code != 0 and outcome.status != RebuildCliStatus.ALREADY_RUNNING:
        print(f"Error: {outcome.message}", file=err)
        for diag in outcome.diagnostics:
            if diag and diag != outcome.message:
                print(f"  {diag}", file=err)
        return exit_code
    repo_name = repo_label(outcome.workspace_root)
    if outcome.status != RebuildCliStatus.REBUILT:
        print(f"Magallan Rebuild — {repo_name}", file=out)
        print(f"  {outcome.message}", file=out)
        return exit_code
    print(f"Magallan Rebuild Complete — {repo_name}", file=out)
    print(f"  Mode    : {outcome.mode.title()}", file=out)
    print(
        f"  Files   : {outcome.total_files} indexed ({outcome.parsed_files} parsed)",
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


def _run_rebuild_guarded(
    plan: IndexCommandPlan,
    options: RebuildCommandOptions,
    out: TextIO,
) -> RebuildCommandOutcome:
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
    scoped = RebuildCommandOptions(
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
        outcome = execute_workspace_rebuild(plan, scoped)
    finally:
        if prev_handler is not None:
            signal.signal(signal.SIGINT, prev_handler)
    if options.on_progress is not None and outcome.status == RebuildCliStatus.REBUILT:
        out.write("\n")
        out.flush()
    return outcome


def _emit_rebuild_abort(
    outcome: RebuildCommandOutcome,
    exit_code: int,
    *,
    as_json: bool,
    out: TextIO,
    err: TextIO,
) -> int:
    if as_json:
        print(outcome.model_dump_json(indent=2), file=out)
    elif exit_code in {0, 130}:
        print(outcome.message, file=out)
    else:
        print(f"Error: {outcome.message}", file=err)
    return exit_code


def handle_rebuild_command(
    args: Sequence[str],
    out: TextIO,
    err: TextIO,
    inp: TextIO,
) -> int:
    """Execute magallan rebuild with preflight SSD guard, confirmation, and mode chooser."""
    parser = argparse.ArgumentParser(prog="magallan rebuild")
    parser.add_argument("--mode", default=None)
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    try:
        if parsed.mode is not None:
            normalize_cli_mode(parsed.mode)
        plan = plan_workspace_rebuild(
            RebuildCommandOptions(
                workspace_root=Path(parsed.workspace), use_local=bool(parsed.local)
            )
        )
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2

    confirmed, conf_msg, conf_code = _confirm_rebuild(
        plan, yes_flag=bool(parsed.yes), out=out, inp=inp
    )
    if not confirmed:
        abort = RebuildCommandOutcome(
            status=RebuildCliStatus.CANCELLED if conf_code in {0, 130} else RebuildCliStatus.FAILED,
            mode=plan.existing_mode,
            workspace_root=plan.workspace_root,
            storage_mode=plan.storage_mode,
            db_path=plan.db_path,
            message=conf_msg,
        )
        return _emit_rebuild_abort(abort, conf_code, as_json=bool(parsed.as_json), out=out, err=err)

    chosen_mode, mode_msg, mode_code = _pick_rebuild_mode(
        plan, raw_mode=parsed.mode, yes_flag=bool(parsed.yes), out=out, inp=inp
    )
    if chosen_mode is None:
        abort_m = RebuildCommandOutcome(
            status=RebuildCliStatus.CANCELLED if mode_code in {0, 130} else RebuildCliStatus.FAILED,
            mode="none",
            workspace_root=plan.workspace_root,
            storage_mode=plan.storage_mode,
            db_path=plan.db_path,
            message=mode_msg,
        )
        return _emit_rebuild_abort(
            abort_m, mode_code, as_json=bool(parsed.as_json), out=out, err=err
        )

    outcome = _run_rebuild_guarded(
        plan,
        RebuildCommandOptions(
            workspace_root=Path(parsed.workspace),
            requested_mode=chosen_mode,
            use_local=bool(parsed.local),
            on_progress=_make_progress_printer(out, quiet=bool(parsed.as_json or parsed.quiet)),
        ),
        out,
    )
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return _EXIT_CODE_BY_REBUILD_STATUS.get(outcome.status, 1)
    return _render_rebuild_text(outcome, out, err)
