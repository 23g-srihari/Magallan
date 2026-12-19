"""OS and workspace discovery helpers plus codebase guards for magallan init."""

import os
import shutil
import sys
from collections import deque
from collections.abc import Mapping
from pathlib import Path

from magallan.adapters.filesystem._editor_registry import (
    GLOBAL_EDITOR_REGISTRY,
    PROJECT_MCP_CANDIDATES,
)
from magallan.domain.indexing import (
    McpTargetSpec,
    has_codebase_manifest_entry,
    is_dangerous_broad_root,
    should_prune_directory,
)
from magallan.domain.parsing import detect_language
from magallan.errors import ConfigurationError

MAX_CODEBASE_PROBE_DEPTH = 3
MAX_CODEBASE_PROBE_ENTRIES = 1200


def _has_codebase_signal(candidate_root: Path) -> bool:
    if (candidate_root / ".magallan" / "index.db").is_file():
        return True
    queue: deque[tuple[Path, int]] = deque([(candidate_root, 0)])
    inspected = 0
    while queue and inspected < MAX_CODEBASE_PROBE_ENTRIES:
        current_dir, depth = queue.popleft()
        try:
            with os.scandir(current_dir) as entries:
                for entry in entries:
                    inspected += 1
                    if inspected > MAX_CODEBASE_PROBE_ENTRIES:
                        return False
                    if has_codebase_manifest_entry(entry.name):
                        return True
                    if entry.is_dir(follow_symlinks=False):
                        if (
                            depth < MAX_CODEBASE_PROBE_DEPTH
                            and not should_prune_directory(entry.name)[0]
                        ):
                            queue.append((Path(entry.path), depth + 1))
                    elif detect_language(entry.name, "") is not None:
                        return True
        except OSError:
            continue
    return False


def validate_init_workspace(raw_root: Path, *, home_dir: Path | None = None) -> Path:
    """Validate that the target workspace exists, is not a broad personal dir, and holds code."""
    resolved = raw_root.expanduser().resolve(strict=False)
    if not resolved.exists() or not resolved.is_dir():
        raise ConfigurationError(
            f"Workspace directory does not exist: {resolved}",
            code="missing_workspace_root",
        )
    blocked, reason = is_dangerous_broad_root(resolved, home_dir=home_dir)
    if blocked:
        raise ConfigurationError(
            f"{reason}. Run inside a specific project folder or pass --workspace PATH.",
            code="blocked_broad_root",
        )
    if not _has_codebase_signal(resolved):
        raise ConfigurationError(
            f"Directory does not look like a codebase yet: {resolved}",
            code="not_a_codebase",
        )
    return resolved


def validate_uninit_workspace(raw_root: Path, *, home_dir: Path | None = None) -> Path:
    """Validate an existing non-broad directory for scoped magallan uninit."""
    resolved = raw_root.expanduser().resolve(strict=False)
    if not resolved.exists() or not resolved.is_dir():
        raise ConfigurationError(
            f"Workspace directory does not exist: {resolved}",
            code="missing_workspace_root",
        )
    blocked, reason = is_dangerous_broad_root(resolved, home_dir=home_dir)
    if blocked:
        raise ConfigurationError(
            f"{reason}. Pass --workspace PATH for a specific project folder.",
            code="blocked_broad_root",
        )
    return resolved


def atomic_write_text(target_path: Path, rendered_text: str) -> None:
    """Write text atomically using a sibling temporary file and os.replace."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_name(f".{target_path.name}.magallan.tmp")
    tmp_path.write_text(rendered_text, encoding="utf-8")
    os.replace(tmp_path, target_path)


def resolve_magallan_command(
    workspace_root: Path,
    *,
    include_workspace: bool = True,
    use_local: bool = False,
    executable_override: str | None = None,
) -> tuple[str, tuple[str, ...]]:
    """Resolve runnable magallan command with optional project workspace pinning."""
    base_prefix: tuple[str, ...] = ()
    chosen_cmd = executable_override.strip() if executable_override else ""
    if not chosen_cmd:
        bin_name = "magallan.exe" if sys.platform.startswith("win") else "magallan"
        sibling_bin = Path(sys.executable).resolve(strict=False).parent / bin_name
        if sibling_bin.is_file():
            chosen_cmd = sibling_bin.as_posix()
        else:
            which_bin = shutil.which("magallan")
            if which_bin:
                chosen_cmd = Path(which_bin).resolve(strict=False).as_posix()
            else:
                chosen_cmd = Path(sys.executable).resolve(strict=False).as_posix()
                base_prefix = ("-m", "magallan")
    serve_args = [*base_prefix, "serve"]
    if include_workspace:
        serve_args.extend(["--workspace", workspace_root.as_posix()])
    if use_local:
        serve_args.append("--local")
    return chosen_cmd, tuple(serve_args)


def discover_project_mcp_targets(
    workspace_root: Path,
    *,
    allow_create_default: bool = False,
) -> tuple[McpTargetSpec, ...]:
    """Return existing workspace MCP configs, creating .mcp.json only when explicitly requested."""
    found: list[McpTargetSpec] = []
    for target_id, label, ed_name, root_fmt, rel_path in PROJECT_MCP_CANDIDATES:
        candidate = workspace_root / rel_path
        if candidate.is_file():
            found.append(
                McpTargetSpec(
                    target_id=target_id,
                    label=label,
                    scope="project",
                    config_path=candidate.as_posix(),
                    root_key=root_fmt,
                    editor_name=ed_name,
                )
            )
    if found or not allow_create_default:
        return tuple(found)
    default_target = PROJECT_MCP_CANDIDATES[0]
    return (
        McpTargetSpec(
            target_id=default_target[0],
            label=default_target[1],
            scope="project",
            config_path=(workspace_root / default_target[4]).as_posix(),
            root_key=default_target[3],
            editor_name=default_target[2],
        ),
    )


def _resolve_os_base_dirs(
    home: Path,
    env_map: Mapping[str, str],
    platform_name: str,
) -> dict[str, Path]:
    if platform_name.startswith("win"):
        appdata_raw = env_map.get("APPDATA", "").strip()
        roaming = (
            Path(appdata_raw).expanduser().resolve(strict=False)
            if appdata_raw
            else (home / "AppData" / "Roaming")
        )
        cfg_dir = home / ".config"
        zed_base = roaming / "Zed"
    elif platform_name == "darwin":
        roaming = home / "Library" / "Application Support"
        cfg_dir = home / ".config"
        zed_base = cfg_dir / "zed"
    else:
        xdg_raw = env_map.get("XDG_CONFIG_HOME", "").strip()
        cfg_dir = (
            Path(xdg_raw).expanduser().resolve(strict=False) if xdg_raw else (home / ".config")
        )
        roaming = cfg_dir
        zed_base = cfg_dir / "zed"
    return {"home": home, "roaming": roaming, "config": cfg_dir, "zed": zed_base}


def discover_installed_global_targets(
    *,
    platform_name: str = sys.platform,
    home_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[McpTargetSpec, ...]:
    """Discover only installed user-level AI editor config files from the registry."""
    home = (home_dir or Path.home()).expanduser().resolve(strict=False)
    env_map = env if env is not None else os.environ
    base_dirs = _resolve_os_base_dirs(home, env_map, platform_name)
    discovered: list[McpTargetSpec] = []
    for editor in GLOBAL_EDITOR_REGISTRY:
        root_dir = base_dirs[editor.base_kind]
        cfg_path = root_dir / editor.rel_path
        probe_exists = (
            editor.probe_rel_dir is not None and (root_dir / editor.probe_rel_dir).is_dir()
        )
        if cfg_path.is_file() or probe_exists:
            discovered.append(
                McpTargetSpec(
                    target_id=editor.target_id,
                    label=f"{editor.editor_name} MCP",
                    scope="global",
                    config_path=cfg_path.as_posix(),
                    root_key=editor.root_key,
                    editor_name=editor.editor_name,
                )
            )
    return tuple(discovered)


def discover_project_rule_targets(
    workspace_root: Path,
    *,
    project_only: bool = False,
    home_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[tuple[str, Path], ...]:
    """Return user-global AI rule targets and only pre-existing repo rule files."""
    targets: list[tuple[str, Path]] = []
    home = (home_dir or Path.home()).expanduser().resolve(strict=False)
    env_map = env if env is not None else os.environ
    base_dirs = _resolve_os_base_dirs(home, env_map, sys.platform)
    if not project_only:
        global_rules: tuple[tuple[str, Path, bool], ...] = (
            ("Gemini Rules", home / ".gemini" / "GEMINI.md", (home / ".gemini").is_dir()),
            ("Claude User Rules", home / ".claude" / "CLAUDE.md", (home / ".claude").is_dir()),
            ("Codex User Rules", home / ".codex" / "AGENTS.md", (home / ".codex").is_dir()),
            (
                "OpenCode User Rules",
                base_dirs["config"] / "opencode" / "AGENTS.md",
                (base_dirs["config"] / "opencode").is_dir(),
            ),
        )
        for label, g_path, exists_flag in global_rules:
            if exists_flag:
                targets.append((label, g_path))
    repo_candidates: tuple[tuple[str, Path, bool], ...] = (
        (
            "AI Rules (AGENTS.md)",
            workspace_root / "AGENTS.md",
            project_only or (workspace_root / "AGENTS.md").is_file(),
        ),
        (
            "Claude Rules (CLAUDE.md)",
            workspace_root / "CLAUDE.md",
            (workspace_root / "CLAUDE.md").is_file(),
        ),
        (
            "Cursor Rules",
            workspace_root / ".cursor" / "rules" / "magallan.mdc",
            (workspace_root / ".cursor").is_dir(),
        ),
        (
            "Copilot Rules",
            workspace_root / ".github" / "copilot-instructions.md",
            (workspace_root / ".github" / "copilot-instructions.md").is_file(),
        ),
    )
    for label, rule_path, should_include in repo_candidates:
        if should_include:
            targets.append((label, rule_path))
    return tuple(targets)
