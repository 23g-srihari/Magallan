"""Deterministic $0.00 CLI Zoom router for unprefixed natural-language questions."""

from collections.abc import Callable, Sequence
from typing import TextIO

_CHANGE_PHRASES = (
    "recent change",
    "what changed",
    "git diff",
    "last commit",
    "modified file",
    "uncommitted",
)
_IMPACT_PHRASES = ("who calls", "what calls", "callers of", "dependencies of", "impact of", "uses ")
_WHERE_PHRASES = ("where is", "where does", "where are", "line number", "find line", "grep ")
_OUTLINE_PHRASES = ("outline of", "outline ", "skeleton of", "classes in", "functions in")
_SHOW_PHRASES = ("show me ", "show ", "source of", "definition of", "code of")
_SERVICE_PHRASES = ("service ", "folder ", "module ")
_OVERVIEW_PHRASES = ("overview", "whole codebase", "architecture", "what does this repo")


_ZOOM_ROUTING_TABLE: tuple[tuple[str, tuple[str, ...], bool], ...] = (
    ("changes", _CHANGE_PHRASES, True),
    ("impact", _IMPACT_PHRASES, False),
    ("where", _WHERE_PHRASES, False),
    ("outline", _OUTLINE_PHRASES, False),
    ("show", _SHOW_PHRASES, False),
    ("service", _SERVICE_PHRASES, False),
    ("overview", _OVERVIEW_PHRASES, False),
)


def classify_zoom_prompt(prompt: str) -> tuple[str, str]:
    """Classify a plain-English question into one of the 8 Zoom commands at $0.00 cost."""
    lowered = f" {prompt.strip().lower()} "
    for cmd_name, phrases, clear_arg in _ZOOM_ROUTING_TABLE:
        if any(phrase in lowered for phrase in phrases):
            return cmd_name, "" if clear_arg else prompt
    return "search", prompt


def _looks_like_natural_prompt(args_list: Sequence[str]) -> bool:
    if not args_list:
        return False
    first = args_list[0].strip()
    if first.startswith("-"):
        return False
    return " " in first or "?" in first or len(args_list) > 1


def try_route_zoom_prompt(
    args_list: Sequence[str],
    handlers: dict[str, Callable[[Sequence[str], TextIO, TextIO], int]],
    streams: tuple[TextIO, TextIO],
) -> int | None:
    """Route an unprefixed multi-word question to the matching Zoom handler cleanly."""
    if not _looks_like_natural_prompt(args_list):
        return None
    prompt_parts: list[str] = []
    flag_args: list[str] = []
    idx = 0
    while idx < len(args_list):
        token = args_list[idx]
        if token.startswith("-"):
            flag_args.append(token)
            if token in {"--workspace", "--max-tokens", "--limit", "--direction", "--depth"} and (
                idx + 1 < len(args_list)
            ):
                idx += 1
                flag_args.append(args_list[idx])
        else:
            prompt_parts.append(token)
        idx += 1
    prompt_text = " ".join(prompt_parts).strip()
    if not prompt_text:
        return None
    zoom_cmd, routed_arg = classify_zoom_prompt(prompt_text)
    handler = handlers.get(zoom_cmd)
    if handler is None:
        return None
    routed_args = ([routed_arg] if routed_arg else []) + flag_args
    return handler(routed_args, streams[0], streams[1])


__all__ = ["classify_zoom_prompt", "try_route_zoom_prompt"]
