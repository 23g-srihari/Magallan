"""Shared CLI help dataclasses, reusable option definitions, and command groups."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CliOptionSpec:
    """Single CLI flag specification shown in detailed command help."""

    flag: str
    meaning: str


@dataclass(frozen=True, slots=True)
class CliCommandSpec:
    """Single CLI command specification rendered in magallan help."""

    name: str
    group: str
    label: str
    summary: str
    usage: str
    example: str
    options: tuple[CliOptionSpec, ...] = ()
    status: str = "ready"


OPT_WORKSPACE = CliOptionSpec("--workspace PATH", "Target a specific repository folder.")
OPT_LOCAL = CliOptionSpec("--local", "Store or read index inside .magallan/ in the repo.")
OPT_JSON = CliOptionSpec("--json", "Print machine-readable JSON output.")
OPT_MODE = CliOptionSpec(
    "--mode fast|smart", "Use 'fast' (exact search, no AI) or 'smart' (adds local AI)."
)
OPT_YES = CliOptionSpec("--yes", "Skip confirmation prompt.")
OPT_TOKENS = CliOptionSpec("--max-tokens N", "Limit output size to N tokens (default 3000).")
OPT_LIMIT = CliOptionSpec("--limit N", "Maximum number of matches to return.")

COMMON_REPO_OPTS = (OPT_WORKSPACE, OPT_LOCAL)
COMMON_ZOOM_OPTS = (OPT_WORKSPACE, OPT_LOCAL, OPT_TOKENS, OPT_JSON)

COMMAND_GROUPS: tuple[str, ...] = (
    "Setup & Workspaces",
    "Indexing & Live Sync",
    "Database Care",
    "Code Exploration & Search",
    "Health",
    "Editor Integration (Internal)",
)
