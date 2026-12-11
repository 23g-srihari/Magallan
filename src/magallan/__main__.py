"""Module entrypoint for python -m magallan diagnostics."""

from importlib.metadata import PackageNotFoundError, version

from magallan.domain.parsing import supported_languages


def main() -> int:
    """Print Magallan runtime version and supported language count."""
    try:
        pkg_version = version("magallan-mcp")
    except PackageNotFoundError:
        pkg_version = "0.1.0"
    print(f"magallan-mcp {pkg_version} | languages={len(supported_languages())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
