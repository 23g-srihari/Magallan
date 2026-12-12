"""Safe subprocess git change reader extracting status and diff hunk line spans."""

import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

from magallan.domain.zoom import ChangeStatus, GitChangesSnapshot, GitFileChange

DEFAULT_GIT_TIMEOUT_SECONDS = 5.0
MIN_PORCELAIN_RECORD_LEN = 4
EMPTY_TREE_HASH = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
HUNK_PATTERN = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
DIFF_HEADER_PATTERN = re.compile(r"^diff --git a/(.+?) b/(.+)$")


def _parse_porcelain_z(raw_output: bytes) -> list[GitFileChange]:
    tokens = [part for part in raw_output.decode("utf-8", errors="replace").split("\0") if part]
    changes: list[GitFileChange] = []
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if len(entry) < MIN_PORCELAIN_RECORD_LEN:
            continue
        code, path_text = entry[:2], entry[3:].replace("\\", "/")
        if "R" in code or "C" in code:
            new_path = tokens[idx].replace("\\", "/") if idx < len(tokens) else path_text
            idx += 1
            changes.append(
                GitFileChange(
                    file_path=new_path, status=ChangeStatus.RENAMED, previous_path=path_text
                )
            )
            continue
        status = _map_status_code(code)
        changes.append(GitFileChange(file_path=path_text, status=status))
    return changes


def _map_status_code(code: str) -> ChangeStatus:
    if code == "??":
        return ChangeStatus.UNTRACKED
    if "D" in code:
        return ChangeStatus.DELETED
    if "A" in code:
        return ChangeStatus.ADDED
    return ChangeStatus.MODIFIED


def parse_unified_diff_hunks(
    diff_text: str,
) -> tuple[dict[str, list[tuple[int, int]]], set[str]]:
    """Extract edited 1-based line spans and binary flags per path without storing raw text."""
    spans_by_path: dict[str, list[tuple[int, int]]] = {}
    binary_paths: set[str] = set()
    current_path: str | None = None
    for line in diff_text.splitlines():
        header_match = DIFF_HEADER_PATTERN.match(line)
        if header_match:
            current_path = header_match.group(2).replace("\\", "/")
            continue
        if line.startswith("+++ b/"):
            current_path = line[6:].strip().replace("\\", "/")
            continue
        if current_path is None:
            continue
        if line.startswith("Binary files ") and line.endswith(" differ"):
            binary_paths.add(current_path)
            continue
        hunk_match = HUNK_PATTERN.match(line)
        if hunk_match:
            start_line = max(1, int(hunk_match.group(1)))
            count = int(hunk_match.group(2)) if hunk_match.group(2) is not None else 1
            end_line = start_line + max(0, count - 1)
            spans_by_path.setdefault(current_path, []).append((start_line, end_line))
    return spans_by_path, binary_paths


def _merge_spans_into_changes(
    base_changes: Sequence[GitFileChange],
    spans_by_path: dict[str, list[tuple[int, int]]],
    binary_paths: set[str],
) -> tuple[GitFileChange, ...]:
    merged: list[GitFileChange] = []
    seen_paths: set[str] = set()
    for change in base_changes:
        seen_paths.add(change.file_path)
        spans = tuple(sorted(set(spans_by_path.get(change.file_path, ()))))
        is_binary = change.is_binary or change.file_path in binary_paths
        merged.append(
            change.model_copy(update={"changed_line_spans": spans, "is_binary": is_binary})
        )
    for file_path in sorted(spans_by_path):
        if file_path not in seen_paths:
            spans = tuple(sorted(set(spans_by_path[file_path])))
            merged.append(
                GitFileChange(
                    file_path=file_path,
                    status=ChangeStatus.MODIFIED,
                    changed_line_spans=spans,
                    is_binary=file_path in binary_paths,
                )
            )
    return tuple(merged)


class SubprocessGitInspector:
    """Safe subprocess GitChangeReader extracting paths and line hunks with timeouts."""

    def __init__(
        self,
        workspace_root: Path,
        *,
        timeout_seconds: float = DEFAULT_GIT_TIMEOUT_SECONDS,
    ) -> None:
        self._workspace_root = workspace_root.resolve()
        self._timeout_seconds = timeout_seconds

    def _run_git(self, args: Sequence[str]) -> subprocess.CompletedProcess[bytes] | None:
        try:
            return subprocess.run(
                ["git", *args],
                cwd=self._workspace_root,
                capture_output=True,
                timeout=self._timeout_seconds,
                check=False,
            )
        except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
            return None

    def read_changes(
        self,
        since: str | None = None,
        *,
        fallback_to_last_commit: bool = False,
    ) -> GitChangesSnapshot:
        """Inspect uncommitted changes (or commit range) without ever crashing on missing git."""
        inside = self._run_git(["rev-parse", "--is-inside-work-tree"])
        if inside is None or inside.returncode != 0:
            return GitChangesSnapshot(is_git_repo=False, scope_label=since or "working-tree")
        head_check = self._run_git(["rev-parse", "--verify", "HEAD"])
        has_commits = head_check is not None and head_check.returncode == 0
        if since is not None:
            return self._read_diff_range(since, has_commits=has_commits)
        status_proc = self._run_git(["status", "--porcelain=v1", "-z"])
        base_changes = _parse_porcelain_z(status_proc.stdout) if status_proc else []
        if not base_changes and fallback_to_last_commit and has_commits:
            parent_check = self._run_git(["rev-parse", "--verify", "HEAD~1"])
            diff_range = (
                "HEAD~1..HEAD"
                if parent_check is not None and parent_check.returncode == 0
                else f"{EMPTY_TREE_HASH}..HEAD"
            )
            return self._read_diff_range(diff_range, has_commits=True)
        spans, binaries = self._collect_working_tree_hunks(has_commits=has_commits)
        merged = _merge_spans_into_changes(base_changes, spans, binaries)
        return GitChangesSnapshot(
            is_git_repo=True,
            scope_label="working-tree",
            has_commits=has_commits,
            changes=merged,
        )

    def _collect_working_tree_hunks(
        self,
        *,
        has_commits: bool,
    ) -> tuple[dict[str, list[tuple[int, int]]], set[str]]:
        spans: dict[str, list[tuple[int, int]]] = {}
        binaries: set[str] = set()
        commands: list[list[str]] = [["diff", "-U0", "--no-renames"]]
        if has_commits:
            commands.append(["diff", "--cached", "-U0", "--no-renames"])
        for cmd in commands:
            proc = self._run_git(cmd)
            if proc is None or proc.returncode != 0:
                continue
            cmd_spans, cmd_bins = parse_unified_diff_hunks(
                proc.stdout.decode("utf-8", errors="replace")
            )
            for fpath, fspans in cmd_spans.items():
                spans.setdefault(fpath, []).extend(fspans)
            binaries |= cmd_bins
        return spans, binaries

    def _read_diff_range(self, diff_range: str, *, has_commits: bool) -> GitChangesSnapshot:
        name_proc = self._run_git(["diff", "--name-status", "-z", diff_range])
        diff_proc = self._run_git(["diff", "-U0", diff_range])
        if name_proc is None or name_proc.returncode != 0 or diff_proc is None:
            return GitChangesSnapshot(
                is_git_repo=True,
                scope_label=diff_range,
                has_commits=has_commits,
                note=f"Unable to read git diff range '{diff_range}'.",
            )
        base_changes = _parse_name_status_z(name_proc.stdout)
        spans, binaries = parse_unified_diff_hunks(
            diff_proc.stdout.decode("utf-8", errors="replace")
        )
        return GitChangesSnapshot(
            is_git_repo=True,
            scope_label=diff_range,
            has_commits=has_commits,
            changes=_merge_spans_into_changes(base_changes, spans, binaries),
        )


def _parse_name_status_z(raw_output: bytes) -> list[GitFileChange]:
    tokens = [part for part in raw_output.decode("utf-8", errors="replace").split("\0") if part]
    changes: list[GitFileChange] = []
    idx = 0
    while idx < len(tokens):
        status_tok = tokens[idx]
        idx += 1
        if idx >= len(tokens):
            break
        first_path = tokens[idx].replace("\\", "/")
        idx += 1
        if status_tok.startswith("R") and idx < len(tokens):
            new_path = tokens[idx].replace("\\", "/")
            idx += 1
            changes.append(
                GitFileChange(
                    file_path=new_path, status=ChangeStatus.RENAMED, previous_path=first_path
                )
            )
            continue
        status = _map_status_code(status_tok[:1])
        changes.append(GitFileChange(file_path=first_path, status=status))
    return changes
