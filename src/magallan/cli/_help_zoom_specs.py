"""Code exploration and search CLI command specifications."""

from magallan.cli._help_types import (
    COMMON_ZOOM_OPTS,
    OPT_LIMIT,
    CliCommandSpec,
    CliOptionSpec,
)

ZOOM_CLI_COMMANDS: tuple[CliCommandSpec, ...] = (
    CliCommandSpec(
        "overview",
        "Code Exploration & Search",
        "overview",
        "Show what this whole codebase does.",
        'magallan overview ["prompt"] [--max-tokens N]',
        'magallan overview "what does this repo do"',
        options=COMMON_ZOOM_OPTS,
        status="step-8.3",
    ),
    CliCommandSpec(
        "service",
        "Code Exploration & Search",
        "service",
        "Show what one folder or service does (+ any indexed issues).",
        "magallan service <path_or_prompt> [--max-tokens N]",
        'magallan service "auth issues"',
        options=COMMON_ZOOM_OPTS,
        status="step-8.3",
    ),
    CliCommandSpec(
        "outline",
        "Code Exploration & Search",
        "outline",
        "Show classes and functions inside one file without long code.",
        "magallan outline <file_or_prompt> [--max-tokens N]",
        "magallan outline src/app.py",
        options=COMMON_ZOOM_OPTS,
        status="step-8.3",
    ),
    CliCommandSpec(
        "impact",
        "Code Exploration & Search",
        "impact",
        "Show what calls it, what it uses, subclasses, and tests.",
        "magallan impact <target_or_prompt> [--direction both|deps|impact]",
        "magallan impact validate_card",
        options=(
            CliOptionSpec(
                "--direction MODE",
                "Show 'both' (default), 'deps' (outgoing), or 'impact' (callers).",
            ),
            CliOptionSpec("--depth N", "Graph depth between 1 and 3 (default 2)."),
            *COMMON_ZOOM_OPTS,
        ),
        status="step-8.3",
    ),
    CliCommandSpec(
        "show",
        "Code Exploration & Search",
        "show",
        "Print the exact full source code of one function or class.",
        "magallan show <name_or_prompt>",
        "magallan show charge_card",
        options=COMMON_ZOOM_OPTS,
        status="step-8.3",
    ),
    CliCommandSpec(
        "search",
        "Code Exploration & Search",
        "search",
        "Search code by plain question or keywords.",
        'magallan search "<prompt>" [--explain] [--limit N]',
        'magallan search "how does login work"',
        options=(
            CliOptionSpec(
                "--explain", "Show why each match ranked where it did (score breakdown)."
            ),
            OPT_LIMIT,
            *COMMON_ZOOM_OPTS,
        ),
        status="step-8.3",
    ),
    CliCommandSpec(
        "where",
        "Code Exploration & Search",
        "where",
        "Find exact file and line places where a name or error appears.",
        "magallan where <token_or_prompt> [--limit N]",
        "magallan where HTTP_429",
        options=(OPT_LIMIT, *COMMON_ZOOM_OPTS),
        status="step-8.3",
    ),
    CliCommandSpec(
        "changes",
        "Code Exploration & Search",
        "changes",
        "Show recent git edits and which functions/tests are affected.",
        "magallan changes [since] [--last-commit]",
        "magallan changes",
        options=(
            CliOptionSpec(
                "--last-commit", "Fall back to the latest commit if working tree is clean."
            ),
            *COMMON_ZOOM_OPTS,
        ),
        status="step-8.3",
    ),
)
