"""CLI handler for magallan doctor system and workspace health checks."""

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.app.doctor_command import DoctorCommandOptions, run_workspace_doctor
from magallan.cli._init_cmd import repo_label
from magallan.domain.indexing import DoctorCheckStatus, DoctorCommandOutcome
from magallan.errors import ConfigurationError

_TAG_BY_STATUS: dict[DoctorCheckStatus, str] = {
    DoctorCheckStatus.OK: "OK  ",
    DoctorCheckStatus.WARN: "WARN",
    DoctorCheckStatus.FAIL: "FAIL",
}


def _render_doctor_text(outcome: DoctorCommandOutcome, out: TextIO) -> int:
    repo_name = repo_label(outcome.workspace_root)
    print(f"Magallan Doctor — {repo_name}", file=out)
    for check in outcome.checks:
        tag = _TAG_BY_STATUS[check.status]
        print(f"  [{tag}] {check.label:<15}: {check.summary}", file=out)
        if check.advice:
            print(f"         -> {check.advice}", file=out)
    print(f"Result: {outcome.message}", file=out)
    return 1 if outcome.status == DoctorCheckStatus.FAIL else 0


def handle_doctor_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Execute magallan doctor cleanly across terminal and IDEs."""
    parser = argparse.ArgumentParser(prog="magallan doctor")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    options = DoctorCommandOptions(
        workspace_root=Path(parsed.workspace),
        use_local=bool(parsed.local),
    )
    try:
        outcome = run_workspace_doctor(options)
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    if parsed.as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return 1 if outcome.status == DoctorCheckStatus.FAIL else 0
    return _render_doctor_text(outcome, out)
