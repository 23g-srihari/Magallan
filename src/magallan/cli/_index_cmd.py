"""CLI argument parsing, Fast/Smart mode menu, progress, and Ctrl+C handling for index."""

import argparse
import signal
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from magallan.app.index_command import (
    IndexCommandOptions,
    execute_workspace_index,
    format_cli_mode_name,
    normalize_cli_mode,
    plan_workspace_index,
)
from magallan.cli._init_cmd import repo_label
from magallan.domain.indexing import (
    IndexCliStatus,
    IndexCommandOutcome,
    IndexCommandPlan,
    IndexingProgress,
    format_bytes_human,
    format_duration_label,
    format_fast_smart_choice_prompt,
)
from magallan.errors import ConfigurationError

_EXIT_CODE_BY_STATUS: dict[IndexCliStatus, int] = {
    IndexCliStatus.INDEXED: 0,
    IndexCliStatus.UPGRADED: 0,
    IndexCliStatus.ALREADY_INDEXED: 0,
    IndexCliStatus.EMPTY_REPO: 0,
    IndexCliStatus.PAUSED: 0,
    IndexCliStatus.PLAN_ONLY: 0,
    IndexCliStatus.CANCELLED: 0,
    IndexCliStatus.PAUSED_EXISTS: 2,
    IndexCliStatus.CORRUPT_DB: 1,
    IndexCliStatus.FAILED: 1,
}


def _read_prompt_choice(inp: TextIO, out: TextIO) -> tuple[str | None, str, int]:
    out.write("Choose mode [1=Fast, 2=Smart] (default 1): ")
    out.flush()
    try:
        raw_line = inp.readline()
    except (KeyboardInterrupt, EOFError) as exc:
        out.write("\n")
        out.flush()
        code = 130 if isinstance(exc, KeyboardInterrupt) else 0
        return None, "Cancelled — nothing changed.", code
    if raw_line == "":
        out.write("\n")
        out.flush()
        return None, "Cancelled — nothing changed.", 0
    answer = raw_line.strip().lower()
    if answer in {"q", "quit", "cancel", "exit"}:
        return None, "Cancelled — nothing changed.", 0
    choice_map = {
        "": "fast",
        "1": "fast",
        "fast": "fast",
        "instant": "fast",
        "2": "smart",
        "smart": "smart",
    }
    picked = choice_map.get(answer)
    if picked is not None:
        return picked, "", 0
    return None, f"Invalid choice {answer!r}. Enter 1 (fast), 2 (smart), or q (cancel).", 2


def _emit_no_mode_chosen(
    outcome: IndexCommandOutcome,
    exit_code: int,
    *,
    as_json: bool,
    out: TextIO,
    err: TextIO,
) -> int:
    if as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return exit_code
    if exit_code in {0, 130}:
        print(outcome.message, file=out)
        return exit_code
    print(f"Error: {outcome.message}", file=err)
    return exit_code


def _choose_interactive_mode(
    plan: IndexCommandPlan,
    *,
    raw_mode: str | None,
    yes_flag: bool,
    out: TextIO,
    inp: TextIO,
) -> tuple[str | None, str, int]:
    if raw_mode is not None:
        return format_cli_mode_name(normalize_cli_mode(raw_mode)), "", 0
    if plan.estimate.total_files == 0 or plan.is_corrupt_db or plan.has_paused_checkpoint:
        return "fast", "", 0
    if plan.existing_mode == "smart" or yes_flag:
        chosen = "smart" if plan.existing_mode in {"fast", "smart"} else "fast"
        return chosen, "", 0
    is_tty = getattr(inp, "isatty", None)
    if not callable(is_tty) or not is_tty():
        return (
            None,
            "No mode selected. Pass --mode fast or --mode smart (or --yes for default fast).",
            2,
        )
    print(format_fast_smart_choice_prompt(plan.estimate), file=out)
    if plan.existing_mode == "fast":
        print(
            f"Note: Already indexed in Fast mode ({plan.existing_files} files). "
            "Choose 2 to upgrade to Smart.",
            file=out,
        )
    return _read_prompt_choice(inp, out)


def _render_plan_text(plan: IndexCommandPlan, out: TextIO) -> int:
    print(f"Magallan Index Plan — {repo_label(plan.workspace_root)}", file=out)
    print(f"  Storage : {plan.storage_mode} ({plan.db_path})", file=out)
    print(f"  Current : {plan.existing_mode} ({plan.existing_files} files)", file=out)
    if plan.estimate.total_files == 0:
        print("  Scan    : No supported source files found.", file=out)
        return 0
    print(format_fast_smart_choice_prompt(plan.estimate), file=out)
    return 0


def _make_progress_printer(
    out: TextIO, *, quiet: bool
) -> Callable[[IndexingProgress], None] | None:
    is_tty = getattr(out, "isatty", None)
    if quiet or not callable(is_tty) or not is_tty():
        return None

    def _emit(event: IndexingProgress) -> None:
        phase_tag = "Phase 1/2 (Fast)" if event.phase == 1 else "Phase 2/2 (Smart)"
        unit = "files" if event.phase == 1 else f"symbols [{event.provider}]"
        eta = format_duration_label(event.eta_seconds)
        out.write(
            f"\r  {phase_tag}: {event.processed}/{event.total} {unit} "
            f"({event.percent:.0f}%) {eta}   "
        )
        out.flush()

    return _emit


def _render_outcome_text(outcome: IndexCommandOutcome, out: TextIO, err: TextIO) -> int:
    exit_code = _EXIT_CODE_BY_STATUS.get(outcome.status, 1)
    if exit_code != 0 and outcome.status != IndexCliStatus.PAUSED_EXISTS:
        print(f"Error: {outcome.message}", file=err)
        for diag in outcome.diagnostics:
            if diag and diag != outcome.message:
                print(f"  {diag}", file=err)
        return exit_code
    repo_name = repo_label(outcome.workspace_root)
    if outcome.status in {
        IndexCliStatus.ALREADY_INDEXED,
        IndexCliStatus.EMPTY_REPO,
        IndexCliStatus.PAUSED_EXISTS,
        IndexCliStatus.PAUSED,
    }:
        print(f"Magallan Index — {repo_name}", file=out)
        print(f"  {outcome.message}", file=out)
        return exit_code
    print(f"Magallan Index Complete — {repo_name}", file=out)
    print(f"  Mode    : {outcome.mode.title()}", file=out)
    print(f"  Files   : {outcome.total_files} indexed ({outcome.parsed_files} parsed)", file=out)
    if outcome.embedded_symbols > 0:
        print(
            f"  Vectors : {outcome.embedded_symbols} AI vectors ({outcome.provider_used})",
            file=out,
        )
    print(
        f"  DB Size : {format_bytes_human(outcome.db_size_bytes)} ({outcome.storage_mode})",
        file=out,
    )
    print(f"  Elapsed : {outcome.elapsed_seconds:.2f}s", file=out)
    return exit_code


def _run_with_interrupt_guard(
    plan: IndexCommandPlan,
    options: IndexCommandOptions,
    out: TextIO,
) -> IndexCommandOutcome:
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
    scoped = IndexCommandOptions(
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
        outcome = execute_workspace_index(plan, scoped)
    finally:
        if prev_handler is not None:
            signal.signal(signal.SIGINT, prev_handler)
    if options.on_progress is not None:
        out.write("\n")
        out.flush()
    return outcome


def handle_index_command(
    args: Sequence[str],
    out: TextIO,
    err: TextIO,
    inp: TextIO,
) -> int:
    """Execute magallan index with Fast/Smart prompt, --plan for IDEs, and Ctrl+C checkpoint."""
    parser = argparse.ArgumentParser(prog="magallan index")
    parser.add_argument("--mode", default=None)
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    try:
        if parsed.mode is not None:
            normalize_cli_mode(parsed.mode)
        plan = plan_workspace_index(
            IndexCommandOptions(workspace_root=Path(parsed.workspace), use_local=bool(parsed.local))
        )
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    if parsed.plan:
        if parsed.as_json:
            print(plan.model_dump_json(indent=2), file=out)
            return 0
        return _render_plan_text(plan, out)

    chosen_mode, prompt_msg, prompt_code = _choose_interactive_mode(
        plan,
        raw_mode=parsed.mode,
        yes_flag=bool(parsed.yes),
        out=out,
        inp=inp,
    )
    if chosen_mode is None:
        abort_status = (
            IndexCliStatus.CANCELLED if prompt_code in {0, 130} else IndexCliStatus.FAILED
        )
        return _emit_no_mode_chosen(
            IndexCommandOutcome(
                status=abort_status,
                mode="none",
                workspace_root=plan.workspace_root,
                storage_mode=plan.storage_mode,
                db_path=plan.db_path,
                message=prompt_msg,
            ),
            prompt_code,
            as_json=bool(parsed.as_json),
            out=out,
            err=err,
        )

    outcome = _run_with_interrupt_guard(
        plan,
        IndexCommandOptions(
            workspace_root=Path(parsed.workspace),
            requested_mode=chosen_mode,
            use_local=bool(parsed.local),
            on_progress=_make_progress_printer(out, quiet=bool(parsed.as_json)),
        ),
        out,
    )
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return _EXIT_CODE_BY_STATUS.get(outcome.status, 1)
    return _render_outcome_text(outcome, out, err)
