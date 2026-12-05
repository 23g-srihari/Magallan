"""Module entrypoint for python -m codepack diagnostics."""

from importlib.metadata import PackageNotFoundError, version

from codepack.domain.parsing import supported_languages


def main() -> int:
    """Print CodePack runtime version and supported language count."""
    try:
        pkg_version = version("codepack-mcp")
    except PackageNotFoundError:
        pkg_version = "0.1.0"
    print(f"codepack-mcp {pkg_version} | languages={len(supported_languages())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
