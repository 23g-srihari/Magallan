"""Magallan CLI help renderer and command lookup helpers."""

from difflib import get_close_matches

from magallan.cli._help_specs import CLI_COMMANDS, COMMAND_GROUPS
from magallan.cli._help_types import CliCommandSpec, CliOptionSpec

COMMANDS_BY_NAME: dict[str, CliCommandSpec] = {spec.name: spec for spec in CLI_COMMANDS}

__all__ = [
    "CLI_COMMANDS",
    "COMMANDS_BY_NAME",
    "COMMAND_GROUPS",
    "CliCommandSpec",
    "CliOptionSpec",
    "render_cli_help",
    "suggest_closest_command",
]


def suggest_closest_command(raw_name: str) -> str | None:
    """Return the closest valid CLI command name for typo recovery."""
    matches = get_close_matches(raw_name.lower(), list(COMMANDS_BY_NAME), n=1, cutoff=0.5)
    return matches[0] if matches else None


def _render_single_command_help(spec: CliCommandSpec) -> str:
    lines = [
        f"magallan {spec.name} ({spec.group})",
        f"  What it does : {spec.summary}",
        f"  Usage        : {spec.usage}",
    ]
    if spec.options:
        lines.append("  Options      :")
        for opt in spec.options:
            lines.append(f"    {opt.flag:<22} {opt.meaning}")
    lines.append(f"  Example      : {spec.example}")
    return "\n".join(lines)


def _render_detailed_all() -> str:
    sections: list[str] = [
        "Magallan — Detailed Command Reference",
        "All commands use OS AppData by default (pass --local to use .magallan/).",
    ]
    for group in COMMAND_GROUPS:
        sections.append("")
        sections.append(f"=== {group} ===")
        for spec in CLI_COMMANDS:
            if spec.group == group:
                sections.append(_render_single_command_help(spec))
                sections.append("")
    return "\n".join(sections).rstrip()


def render_cli_help(command_name: str | None = None) -> tuple[str, int]:
    """Render grouped CLI help, full 'detail' guide, or one command's flags."""
    if command_name is not None and command_name.strip():
        clean = command_name.strip().lower()
        if clean in {"detail", "details", "--detail"}:
            return _render_detailed_all(), 0
        spec = COMMANDS_BY_NAME.get(clean)
        if spec is None:
            hint = suggest_closest_command(clean)
            extra = f" Did you mean '{hint}'?" if hint else ""
            return (
                f"Unknown command '{command_name}'.{extra} Run 'magallan help' for all commands.",
                2,
            )
        return _render_single_command_help(spec), 0

    lines = [
        "Magallan — Local AST + AI Code Context Engine",
        "All commands store indexes in OS AppData by default (pass --local to use .magallan/).",
        "",
    ]
    for group in COMMAND_GROUPS:
        lines.append(f"{group}:")
        for spec in CLI_COMMANDS:
            if spec.group == group:
                lines.append(f"  {spec.label:<16} {spec.summary}")
        lines.append("")
    lines.append(
        "Tip: Run 'magallan help detail' for all flags, "
        "or 'magallan help COMMAND' (e.g. 'magallan help status') for one."
    )
    return "\n".join(lines).rstrip(), 0
