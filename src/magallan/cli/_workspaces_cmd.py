"""CLI handlers for magallan workspaces, prune, and config commands."""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from magallan.adapters.storage import (
    find_prunable_workspaces,
    list_stored_workspaces,
    prune_stored_workspaces,
    read_workspace_config_snapshot,
    resolve_global_indexes_root,
)
from magallan.domain.indexing import (
    PruneWorkspacesResult,
    WorkspaceConfigSnapshot,
    WorkspaceEntryStatus,
    format_bytes_human,
)
from magallan.errors import ConfigurationError


def handle_workspaces_command(args: Sequence[str], out: TextIO) -> int:
    """List every indexed repository in Global AppData."""
    parser = argparse.ArgumentParser(prog="magallan workspaces")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))
    entries = list_stored_workspaces()
    if parsed.as_json:
        payload = [entry.model_dump(mode="json") for entry in entries]
        print(json.dumps(payload, indent=2), file=out)
        return 0
    indexes_root = resolve_global_indexes_root().as_posix()
    if not entries:
        print(f"No indexed repositories found in {indexes_root}.", file=out)
        return 0
    print(f"Indexed repositories in {indexes_root}:", file=out)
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
            file=out,
        )
    print(f"Total: {len(entries)} workspace(s), {format_bytes_human(total_bytes)}", file=out)
    if needs_prune:
        print(
            "Tip: Run 'magallan prune --dry-run' to clean up missing-repo/orphan entries.",
            file=out,
        )
    return 0


def _confirm_prune(
    count: int, total_bytes: int, streams: tuple[TextIO, TextIO, TextIO]
) -> tuple[bool, int]:
    out, err, inp = streams
    is_tty = bool(getattr(inp, "isatty", lambda: False)())
    if not is_tty:
        print(
            "Refusing to prune without confirmation in non-interactive mode. "
            "Pass --yes to confirm or --dry-run to preview.",
            file=err,
        )
        return False, 2
    out.write(f"Remove {count} stale index(es) and free {format_bytes_human(total_bytes)}? [y/N]: ")
    out.flush()
    try:
        raw_line = inp.readline()
    except KeyboardInterrupt:
        print("\nCancelled.", file=err)
        return False, 130
    except EOFError:
        print("Cancelled.", file=out)
        return False, 0
    if raw_line == "":
        print("\nCancelled.", file=out)
        return False, 0
    if raw_line.strip().lower() in {"y", "yes"}:
        return True, 0
    print("Cancelled.", file=out)
    return False, 0


def _render_prune_outcome(
    outcome: PruneWorkspacesResult,
    *,
    as_json: bool,
    out: TextIO,
    err: TextIO,
) -> int:
    if as_json:
        print(outcome.model_dump_json(indent=2), file=out)
        return 1 if outcome.failed else 0
    if outcome.dry_run:
        print(
            f"Dry run — {len(outcome.candidates)} stale workspace(s) would be removed:",
            file=out,
        )
        for entry in outcome.candidates:
            print(
                f"  {entry.folder_key}  {format_bytes_human(entry.size_bytes):>8}  "
                f"[{entry.status.value}]  {entry.workspace_root}",
                file=out,
            )
        print(f"Would free {format_bytes_human(outcome.freed_bytes)}.", file=out)
        return 0
    freed_label = format_bytes_human(outcome.freed_bytes)
    print(
        f"Removed {len(outcome.removed)} stale workspace(s), freed {freed_label}.",
        file=out,
    )
    for folder_key, err_msg in outcome.failed:
        print(f"Failed removing {folder_key}: {err_msg}", file=err)
    return 1 if outcome.failed else 0


def handle_prune_command(args: Sequence[str], out: TextIO, err: TextIO, inp: TextIO) -> int:
    """Remove stale AppData workspace indexes safely."""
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
                file=out,
            )
        else:
            print("No stale workspaces to prune.", file=out)
        return 0

    total_bytes = sum(entry.size_bytes for entry in candidates)
    if not parsed.dry_run and not parsed.yes:
        proceed, cancel_code = _confirm_prune(len(candidates), total_bytes, (out, err, inp))
        if not proceed:
            return cancel_code

    outcome = prune_stored_workspaces(dry_run=bool(parsed.dry_run))
    return _render_prune_outcome(outcome, as_json=bool(parsed.as_json), out=out, err=err)


def _render_config_snapshot(snap: WorkspaceConfigSnapshot, out: TextIO) -> int:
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
    print("\n".join(lines), file=out)
    return 0


def handle_config_command(args: Sequence[str], out: TextIO, err: TextIO) -> int:
    """Display workspace storage and auto-tuned CPU/GPU configuration."""
    parser = argparse.ArgumentParser(prog="magallan config")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parsed = parser.parse_args(list(args))

    try:
        snap = read_workspace_config_snapshot(Path(parsed.workspace), use_local=bool(parsed.local))
    except ConfigurationError as exc:
        print(f"Error: {exc}", file=err)
        return 2
    if parsed.as_json:
        print(snap.model_dump_json(indent=2), file=out)
        return 0
    return _render_config_snapshot(snap, out)
