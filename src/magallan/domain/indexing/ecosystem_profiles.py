"""Core classified ecosystem ignore profiles (JS/Web, Python, Systems, Rust/Go, JVM, Mobile)."""

from magallan.domain.contracts import MagallanContract


class EcosystemIgnoreProfile(MagallanContract):
    """Directory, lockfile, and artifact rules owned by one language ecosystem."""

    ecosystem_id: str
    languages: frozenset[str]
    pruned_dirs: frozenset[str] = frozenset()
    lockfiles: frozenset[str] = frozenset()
    artifact_suffixes: tuple[str, ...] = ()


CORE_ECOSYSTEM_IGNORE_PROFILES: tuple[EcosystemIgnoreProfile, ...] = (
    EcosystemIgnoreProfile(
        ecosystem_id="js_web",
        languages=frozenset(
            {
                "javascript",
                "jsx",
                "typescript",
                "tsx",
                "vue",
                "svelte",
                "astro",
                "html",
                "css",
                "scss",
                "pug",
                "twig",
                "actionscript",
            }
        ),
        pruned_dirs=frozenset(
            {
                "node_modules",
                ".pnpm-store",
                ".yarn",
                ".pnp",
                "bower_components",
                "jspm_packages",
                ".next",
                ".nuxt",
                ".svelte-kit",
                ".astro",
                ".output",
                ".remix",
                ".turbo",
                ".parcel-cache",
                ".rollup.cache",
                ".vite",
                ".webpack",
                ".angular",
                ".nx",
                ".vercel",
                ".open-next",
                ".sst",
                ".expo",
                ".expo-shared",
                "web-build",
                "storybook-static",
                ".docusaurus",
                ".nyc_output",
                "playwright-report",
            }
        ),
        lockfiles=frozenset(
            {
                "package-lock.json",
                "yarn.lock",
                "pnpm-lock.yaml",
                "bun.lock",
                "bun.lockb",
                "npm-shrinkwrap.json",
                ".yarn-integrity",
                ".pnp.cjs",
                ".pnp.loader.mjs",
            }
        ),
        artifact_suffixes=(
            ".min.js",
            ".min.mjs",
            ".min.cjs",
            ".min.css",
            ".min.html",
            ".bundle.js",
            ".bundle.mjs",
            ".chunk.js",
            ".chunk.css",
            ".js.map",
            ".mjs.map",
            ".cjs.map",
            ".css.map",
            ".d.ts.map",
            ".tsbuildinfo",
        ),
    ),
    EcosystemIgnoreProfile(
        ecosystem_id="python_starlark",
        languages=frozenset({"python", "cython", "starlark"}),
        pruned_dirs=frozenset(
            {
                ".venv",
                "venv",
                ".virtualenv",
                "virtualenv",
                "__pypackages__",
                ".pdm-build",
                "__pycache__",
                ".pytest_cache",
                ".mypy_cache",
                ".pytype",
                ".pyre",
                ".ruff_cache",
                ".hypothesis",
                ".tox",
                ".nox",
                ".eggs",
                "htmlcov",
                ".ipynb_checkpoints",
            }
        ),
        lockfiles=frozenset(
            {"poetry.lock", "uv.lock", "pipfile.lock", "pdm.lock", "conda-lock.yml"}
        ),
        artifact_suffixes=(".pyc", ".pyo", ".pyd"),
    ),
    EcosystemIgnoreProfile(
        ecosystem_id="c_cpp_systems",
        languages=frozenset(
            {
                "c",
                "cpp",
                "objc",
                "cuda",
                "arduino",
                "d",
                "zig",
                "nim",
                "pony",
                "wgsl",
                "glsl",
                "hlsl",
                "llvm",
                "cmake",
                "ninja",
                "meson",
                "make",
                "just",
            }
        ),
        pruned_dirs=frozenset(
            {
                "cmakefiles",
                "_deps",
                ".zig-cache",
                "zig-cache",
                "zig-out",
                "nimcache",
                ".xmake",
                ".ccls-cache",
                ".clangd",
                ".conan",
            }
        ),
        lockfiles=frozenset(
            {"compile_commands.json", "cmakecache.txt", "cmake_install.cmake", ".ninja_log"}
        ),
        artifact_suffixes=(
            ".o",
            ".obj",
            ".lo",
            ".la",
            ".a",
            ".lib",
            ".so",
            ".dylib",
            ".dll",
            ".exe",
            ".pdb",
            ".pch",
            ".gch",
            ".pcm",
            ".gcno",
            ".gcda",
            ".gcov",
            ".profraw",
            ".profdata",
            ".bc",
            ".wasm",
            ".ninja_deps",
        ),
    ),
    EcosystemIgnoreProfile(
        ecosystem_id="rust_go",
        languages=frozenset(
            {"rust", "go", "gomod", "v", "odin", "gleam", "hare", "solidity", "cairo"}
        ),
        lockfiles=frozenset({"cargo.lock", "go.sum", "go.work.sum"}),
        artifact_suffixes=(".rlib", ".rmeta"),
    ),
    EcosystemIgnoreProfile(
        ecosystem_id="jvm_dotnet",
        languages=frozenset(
            {"java", "kotlin", "scala", "groovy", "csharp", "fsharp", "powershell", "apex"}
        ),
        pruned_dirs=frozenset(
            {
                ".gradle",
                ".m2",
                ".kotlin",
                ".bsp",
                ".bloop",
                ".metals",
                ".nuget",
                "testresults",
                "benchmarkdotnet.artifacts",
            }
        ),
        lockfiles=frozenset({"gradle.lockfile", "packages.lock.json", "project.assets.json"}),
        artifact_suffixes=(".class", ".jar", ".war", ".ear", ".dex", ".nupkg", ".snupkg"),
    ),
    EcosystemIgnoreProfile(
        ecosystem_id="mobile_apple_dart",
        languages=frozenset({"swift", "dart"}),
        pruned_dirs=frozenset(
            {
                "pods",
                "carthage",
                ".swiftpm",
                "deriveddata",
                "xcuserdata",
                ".dart_tool",
                ".pub-cache",
                ".fvm",
                ".cxx",
                ".externalnativebuild",
            }
        ),
        lockfiles=frozenset(
            {"podfile.lock", "package.resolved", "cartfile.resolved", "pubspec.lock"}
        ),
        artifact_suffixes=(".ipa", ".apk", ".aab"),
    ),
)
