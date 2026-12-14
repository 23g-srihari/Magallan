"""Module entrypoint for python -m magallan diagnostics and stdio MCP server."""

import argparse
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from magallan.adapters.mcp import serve_mcp_stdio
from magallan.domain.parsing import supported_languages


def main(argv: list[str] | None = None) -> int:
    """Print runtime info or start the stdio MCP server when invoked with 'serve'."""
    args_list = sys.argv[1:] if argv is None else argv
    if args_list and args_list[0] == "serve":
        parser = argparse.ArgumentParser(prog="magallan serve")
        parser.add_argument("--workspace", default="")
        parsed = parser.parse_args(args_list[1:])
        root = Path(parsed.workspace) if parsed.workspace else None
        return serve_mcp_stdio(workspace_root=root)
    try:
        pkg_version = version("magallan-mcp")
    except PackageNotFoundError:
        pkg_version = "0.1.0"
    print(f"magallan-mcp {pkg_version} | languages={len(supported_languages())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
