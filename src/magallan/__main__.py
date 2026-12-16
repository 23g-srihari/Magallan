"""Module entrypoint for python -m magallan CLI and stdio MCP server."""

from collections.abc import Sequence

from magallan.cli import run_cli


def main(argv: Sequence[str] | None = None) -> int:
    """Execute the Magallan CLI entrypoint cleanly."""
    try:
        return run_cli(argv)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
