"""Read-only system and workspace health diagnostics for magallan doctor."""

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from magallan.adapters.filesystem._editor_targets import (
    discover_installed_global_targets,
    discover_project_mcp_targets,
    validate_uninit_workspace,
)
from magallan.adapters.storage import (
    is_workspace_job_active,
    resolve_backup_path,
    resolve_workspace_storage_settings,
    verify_backup_snapshot,
)
from magallan.adapters.storage.sqlite_health import inspect_db_readonly
from magallan.app._doctor_runtime import (
    check_grammars,
    check_smart_ai,
    check_system_hardware,
)
from magallan.app.index_command import measure_db_files_bytes
from magallan.config import MagallanSettings
from magallan.domain.indexing import (
    PHASE1_SSD_BUFFER_BYTES,
    DoctorCheckItem,
    DoctorCheckStatus,
    DoctorCommandOutcome,
    McpTargetFormat,
    format_bytes_human,
    is_magallan_configured_in_toml,
)

_WARN_SSD_BYTES = 2_000_000_000


@dataclass(frozen=True, slots=True)
class DoctorCommandOptions:
    """Bundled inputs for running read-only magallan doctor diagnostics."""

    workspace_root: Path
    use_local: bool = False
    data_dir_override: Path | None = None
    home_dir: Path | None = None
    free_bytes_fn: Callable[[], int] | None = None
    memory_info_fn: Callable[[], tuple[int, int]] | None = None


def _nearest_existing_dir(target_path: Path) -> Path:
    cursor = target_path
    while not cursor.exists() and cursor.parent != cursor:
        cursor = cursor.parent
    return cursor


def _check_index_db(
    resolved: Path,
    settings_ro: MagallanSettings,
    db_path: Path,
    storage_mode: str,
) -> DoctorCheckItem:
    bak_path = resolve_backup_path(resolved, settings_ro)
    has_bak = bak_path.is_file()
    bak_valid = verify_backup_snapshot(resolved, settings=settings_ro) if has_bak else False
    health = inspect_db_readonly(db_path, settings_ro)
    if not health.db_exists:
        if bak_valid:
            return DoctorCheckItem(
                key="db",
                label="Index DB",
                status=DoctorCheckStatus.WARN,
                summary="Index DB missing, but verified .bak backup exists.",
                advice="Run 'magallan restore' to recover from .bak, or 'magallan index'.",
            )
        return DoctorCheckItem(
            key="db",
            label="Index DB",
            status=DoctorCheckStatus.WARN,
            summary="Not indexed yet.",
            advice="Run 'magallan index' first.",
        )
    if not health.is_healthy:
        reason = health.status_reason.value if health.status_reason is not None else "corrupt"
        cmd = "magallan restore" if bak_valid else "magallan rebuild"
        return DoctorCheckItem(
            key="db",
            label="Index DB",
            status=DoctorCheckStatus.FAIL,
            summary=f"Index DB is damaged ({reason}).",
            advice=f"Run '{cmd}' to repair or rebuild.",
        )
    active, pid = is_workspace_job_active(db_path)
    size_str = format_bytes_human(measure_db_files_bytes(db_path))
    bak_note = ", verified .bak present" if bak_valid else ""
    lock_note = f", active job PID {pid}" if active and pid is not None else ""
    return DoctorCheckItem(
        key="db",
        label="Index DB",
        status=DoctorCheckStatus.OK,
        summary=f"Healthy ({size_str}, {storage_mode}{bak_note}{lock_note}).",
    )


def _check_ssd_space(db_path: Path, free_bytes_fn: Callable[[], int] | None) -> DoctorCheckItem:
    probe_dir = _nearest_existing_dir(db_path.parent)
    free_bytes = free_bytes_fn() if free_bytes_fn is not None else shutil.disk_usage(probe_dir).free
    free_str = format_bytes_human(free_bytes)
    if free_bytes < PHASE1_SSD_BUFFER_BYTES:
        return DoctorCheckItem(
            key="ssd",
            label="SSD Space",
            status=DoctorCheckStatus.FAIL,
            summary=f"Low free space ({free_str} free; below safety buffer).",
            advice="Free disk space so indexing, compact, and backup can run safely.",
        )
    if free_bytes < _WARN_SSD_BYTES:
        return DoctorCheckItem(
            key="ssd",
            label="SSD Space",
            status=DoctorCheckStatus.WARN,
            summary=f"Tight free space ({free_str} free; >= 2 GB recommended).",
            advice="Consider freeing space before indexing large repos or compacting.",
        )
    return DoctorCheckItem(
        key="ssd",
        label="SSD Space",
        status=DoctorCheckStatus.OK,
        summary=f"{free_str} free on index drive.",
    )


def _check_editor_mcp(resolved: Path, home_dir: Path | None) -> DoctorCheckItem:
    targets = (
        *discover_project_mcp_targets(resolved),
        *discover_installed_global_targets(home_dir=home_dir),
    )
    connected: list[str] = []
    for target in targets:
        cfg_path = Path(target.config_path)
        if cfg_path.is_file():
            try:
                raw_text = cfg_path.read_text(encoding="utf-8")
            except OSError:
                continue
            is_connected = (
                is_magallan_configured_in_toml(raw_text)
                if target.root_key == McpTargetFormat.CODEX_TOML
                else '"magallan"' in raw_text
            )
            if is_connected:
                connected.append(target.editor_name)
    if connected:
        names = ", ".join(dict.fromkeys(connected))
        return DoctorCheckItem(
            key="editors",
            label="Editor MCP",
            status=DoctorCheckStatus.OK,
            summary=f"Connected to {names}.",
        )
    return DoctorCheckItem(
        key="editors",
        label="Editor MCP",
        status=DoctorCheckStatus.WARN,
        summary="No AI editors connected yet.",
        advice="Run 'magallan init' to connect your AI editors.",
    )


def run_workspace_doctor(options: DoctorCommandOptions) -> DoctorCommandOutcome:
    """Run all 6 read-only system and workspace health checks cleanly."""
    resolved = validate_uninit_workspace(options.workspace_root, home_dir=options.home_dir)
    settings_ro, record, db_path = resolve_workspace_storage_settings(
        resolved,
        use_local=options.use_local,
        data_dir_override=options.data_dir_override,
        write_meta=False,
    )
    checks = (
        _check_index_db(resolved, settings_ro, db_path, record.storage_mode),
        _check_ssd_space(db_path, options.free_bytes_fn),
        check_system_hardware(options.memory_info_fn),
        check_grammars(),
        check_smart_ai(settings_ro, options.home_dir),
        _check_editor_mcp(resolved, options.home_dir),
    )
    passed = sum(1 for check in checks if check.status == DoctorCheckStatus.OK)
    warns = sum(1 for check in checks if check.status == DoctorCheckStatus.WARN)
    fails = sum(1 for check in checks if check.status == DoctorCheckStatus.FAIL)
    overall = (
        DoctorCheckStatus.FAIL
        if fails > 0
        else (DoctorCheckStatus.WARN if warns > 0 else DoctorCheckStatus.OK)
    )
    return DoctorCommandOutcome(
        status=overall,
        workspace_root=record.workspace_root,
        storage_mode=record.storage_mode,
        db_path=db_path.as_posix(),
        checks=checks,
        passed_count=passed,
        warn_count=warns,
        fail_count=fails,
        message=(
            f"Doctor found {fails} issue(s) to fix."
            if fails > 0
            else (
                f"Ready with {warns} advisory note(s)."
                if warns > 0
                else "All health checks passed."
            )
        ),
    )


__all__ = ["DoctorCommandOptions", "run_workspace_doctor"]
