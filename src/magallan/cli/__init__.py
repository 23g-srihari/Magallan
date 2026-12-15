"""Command-line interface package for Magallan."""

from magallan.cli.app import run_cli
from magallan.cli.help_catalog import CLI_COMMANDS, CliCommandSpec, render_cli_help

__all__ = ["CLI_COMMANDS", "CliCommandSpec", "render_cli_help", "run_cli"]
