"""Pure .gitignore / .magallanignore parser and layered path-filtering engine."""

import re
from collections.abc import Sequence
from functools import lru_cache

from magallan.domain.contracts import MagallanContract
from magallan.domain.indexing.ignore_artifacts import (
    is_redundant_artifact_name,
    is_secret_filename,
)
from magallan.domain.indexing.ignore_catalog import (
    is_always_pruned_dir,
    is_context_output_dir,
    strip_path_parts,
)

UTF8_BOM = "\ufeff"
MIN_ESCAPED_SUFFIX_LEN = 2


class IgnoreRule(MagallanContract):
    """Parsed gitignore-style pattern bound to its originating directory scope."""

    scope_dir: str = ""
    pattern: str
    negated: bool = False
    dir_only: bool = False
    anchored: bool = False
    has_slash: bool = False


def _strip_unescaped_trailing_spaces(raw_line: str) -> str:
    idx = len(raw_line)
    while idx > 0 and raw_line[idx - 1] == " ":
        if idx >= MIN_ESCAPED_SUFFIX_LEN and raw_line[idx - 2] == "\\":
            break
        idx -= 1
    return raw_line[:idx]


def _unescape_prefix(text: str) -> str:
    if text.startswith((r"\#", r"\!")):
        return text[1:]
    return text.replace(r"\ ", " ")


def parse_ignore_lines(raw_text: str, *, scope_dir: str = "") -> tuple[IgnoreRule, ...]:
    """Parse .gitignore or .magallanignore text into ordered IgnoreRule contracts."""
    clean_scope = scope_dir.replace("\\", "/").strip("/")
    rules: list[IgnoreRule] = []
    for index, line in enumerate(raw_text.splitlines()):
        text = line.lstrip(UTF8_BOM) if index == 0 else line
        text = _strip_unescaped_trailing_spaces(text.rstrip("\r"))
        if not text or text.startswith("#"):
            continue
        negated = text.startswith("!")
        body = text[1:] if negated else text
        body = _unescape_prefix(body)
        if not body:
            continue
        dir_only = body.endswith("/")
        body = body.rstrip("/")
        anchored = body.startswith("/")
        body = body.lstrip("/")
        if not body:
            continue
        rules.append(
            IgnoreRule(
                scope_dir=clean_scope,
                pattern=body,
                negated=negated,
                dir_only=dir_only,
                anchored=anchored,
                has_slash="/" in body,
            )
        )
    return tuple(rules)


def _translate_char_class(pattern: str, start_idx: int) -> tuple[str, int]:
    end_idx = start_idx + 1
    if end_idx < len(pattern) and pattern[end_idx] == "!":
        end_idx += 1
    if end_idx < len(pattern) and pattern[end_idx] == "]":
        end_idx += 1
    while end_idx < len(pattern) and pattern[end_idx] != "]":
        end_idx += 1
    if end_idx >= len(pattern):
        return r"\[", start_idx + 1
    inner = pattern[start_idx + 1 : end_idx]
    if inner.startswith("!"):
        inner = "^" + inner[1:]
    return f"[{inner}]", end_idx + 1


@lru_cache(maxsize=2048)
def _compile_glob_regex(pattern: str) -> re.Pattern[str]:
    tokens: list[str] = ["^"]
    idx, total = 0, len(pattern)
    while idx < total:
        char = pattern[idx]
        if pattern.startswith("**/", idx):
            tokens.append("(?:.+/)?")
            idx += 3
        elif pattern.startswith("/**", idx):
            tokens.append("(?:/.*)?")
            idx += 3
        elif pattern.startswith("**", idx):
            tokens.append(".*")
            idx += 2
        elif char == "*":
            tokens.append("[^/]*")
            idx += 1
        elif char == "?":
            tokens.append("[^/]")
            idx += 1
        elif char == "[":
            group_expr, idx = _translate_char_class(pattern, idx)
            tokens.append(group_expr)
        else:
            tokens.append(re.escape(char))
            idx += 1
    tokens.append("$")
    return re.compile("".join(tokens))


def _matches_single_rule(sub_path: str, is_dir: bool, rule: IgnoreRule) -> bool:
    regex = _compile_glob_regex(rule.pattern)
    if rule.dir_only:
        segments = sub_path.split("/")
        dir_segments = segments if is_dir else segments[:-1]
        if rule.anchored or rule.has_slash:
            return any(
                regex.match("/".join(dir_segments[: pos + 1])) is not None
                for pos in range(len(dir_segments))
            )
        return any(regex.match(seg) is not None for seg in dir_segments)
    if rule.anchored or rule.has_slash:
        return regex.match(sub_path) is not None
    return regex.match(sub_path.rsplit("/", maxsplit=1)[-1]) is not None


def _scoped_subpath(rel_posix_path: str, scope_dir: str) -> str | None:
    if not scope_dir:
        return rel_posix_path
    prefix = f"{scope_dir}/"
    if not rel_posix_path.startswith(prefix):
        return None
    return rel_posix_path[len(prefix) :]


def matches_ignore_rules(
    rel_posix_path: str,
    *,
    is_dir: bool,
    rules: Sequence[IgnoreRule],
) -> bool | None:
    """Evaluate ordered IgnoreRules returning True (ignored), False (!kept), or None."""
    clean = rel_posix_path.replace("\\", "/").strip("/")
    if not clean:
        return None
    decision: bool | None = None
    for rule in rules:
        sub_path = _scoped_subpath(clean, rule.scope_dir)
        if sub_path is None:
            continue
        if _matches_single_rule(sub_path, is_dir, rule):
            decision = not rule.negated
    return decision


def should_prune_directory(
    rel_dir_path: str,
    *,
    has_adjacent_manifest: bool = False,
    rules: Sequence[IgnoreRule] = (),
) -> tuple[bool, str]:
    """Decide if a directory should be skipped before descending ('always'|'output'|'ignore')."""
    clean = rel_dir_path.replace("\\", "/").strip("/")
    if not clean:
        return False, ""
    parts = strip_path_parts(clean)
    dir_name = parts[-1]
    if is_always_pruned_dir(dir_name):
        return True, "always"
    rule_match = matches_ignore_rules(clean, is_dir=True, rules=rules)
    if rule_match is True:
        return True, "ignore"
    if rule_match is False:
        return False, ""
    if is_context_output_dir(dir_name, parts[:-1], has_adjacent_manifest=has_adjacent_manifest):
        return True, "output"
    return False, ""


def classify_file_redundancy(
    rel_file_path: str,
    *,
    rules: Sequence[IgnoreRule] = (),
) -> str | None:
    """Return skip reason ('secret'|'redundant'|'ignore') or None when file passes filter."""
    clean = rel_file_path.replace("\\", "/").strip("/")
    if not clean:
        return "ignore"
    file_name = clean.rsplit("/", maxsplit=1)[-1]
    if is_secret_filename(file_name):
        return "secret"
    if is_redundant_artifact_name(file_name):
        return "redundant"
    if matches_ignore_rules(clean, is_dir=False, rules=rules) is True:
        return "ignore"
    return None
