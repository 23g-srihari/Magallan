"""Git repository inspection adapters implementing GitChangeReader."""

from magallan.adapters.git.git_inspector import SubprocessGitInspector, parse_unified_diff_hunks

__all__ = ["SubprocessGitInspector", "parse_unified_diff_hunks"]
