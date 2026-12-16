"""End-to-end tests for cross-OS global AppData storage and plain-English CLI help."""

import io
from pathlib import Path

from magallan.adapters.storage import (
    SqliteIndexStore,
    SqliteZoomReader,
    create_db_backup,
    read_workspace_record,
    resolve_workspace_storage_settings,
)
from magallan.adapters.tokens import TiktokenCounter
from magallan.app import (
    ContextZoomService,
    IndexingDependencies,
    IndexingService,
    McpWorkspaceRuntime,
)
from magallan.cli import CLI_COMMANDS, run_cli
from magallan.domain.indexing import (
    IndexingMode,
    build_workspace_folder_name,
    resolve_os_indexes_root,
    sanitize_repo_slug,
)
from tests.test_multicore_and_gpu_burst import _FakeCodeParser


def test_storage_home_cross_os_slugs_collisions_and_casing(tmp_path: Path) -> None:
    """Resolve AppData paths across OSes while avoiding same-name and casing collisions."""
    assert sanitize_repo_slug("My App (v2)!!") == "my-app-v2"
    assert sanitize_repo_slug("!!!") == "repo"

    same_a = tmp_path / "work" / "api"
    same_b = tmp_path / "personal" / "api"
    folder_a = build_workspace_folder_name(same_a, platform_name="win32")
    folder_b = build_workspace_folder_name(same_b, platform_name="win32")
    assert folder_a.startswith("api-")
    assert folder_b.startswith("api-")
    assert folder_a != folder_b

    upper_win = build_workspace_folder_name(Path("C:/Dev/CodePack"), platform_name="win32")
    lower_win = build_workspace_folder_name(Path("c:/dev/codepack"), platform_name="win32")
    assert upper_win == lower_win

    win_dir = resolve_os_indexes_root(
        platform_name="win32", env={"LOCALAPPDATA": str(tmp_path / "localapp")}, home_dir=tmp_path
    )
    assert win_dir == (tmp_path / "localapp" / "Magallan" / "indexes").resolve(strict=False)
    mac_dir = resolve_os_indexes_root(platform_name="darwin", env={}, home_dir=tmp_path)
    assert mac_dir == (
        tmp_path / "Library" / "Application Support" / "Magallan" / "indexes"
    ).resolve(strict=False)
    lin_dir = resolve_os_indexes_root(
        platform_name="linux", env={"XDG_DATA_HOME": str(tmp_path / "xdg")}, home_dir=tmp_path
    )
    assert lin_dir == (tmp_path / "xdg" / "magallan" / "indexes").resolve(strict=False)
    override_dir = resolve_os_indexes_root(
        platform_name="win32",
        env={"MAGALLAN_DATA_DIR": str(tmp_path / "custom")},
        home_dir=tmp_path,
    )
    assert override_dir == (tmp_path / "custom" / "indexes").resolve(strict=False)


def test_global_appdata_storage_leaves_repo_clean_and_supports_local_opt_in(
    tmp_path: Path,
) -> None:
    """Keep indexed repos free of .magallan files by default and honor --local opt-in."""
    repo = tmp_path / "clean_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("def hello() -> int:\n    return 1\n", encoding="utf-8")
    data_home = tmp_path / "appdata"

    cfg, record, db_path = resolve_workspace_storage_settings(
        repo, use_local=False, data_dir_override=data_home
    )
    assert not (repo / ".magallan").exists()
    assert db_path.parent == Path(cfg.index_storage_dir or "")
    saved_meta = read_workspace_record(db_path.parent)
    assert saved_meta is not None
    assert saved_meta.workspace_root == record.workspace_root
    assert saved_meta.is_local is False

    deps = IndexingDependencies(parser=_FakeCodeParser(), free_bytes_fn=lambda: 50_000_000_000)
    with IndexingService(repo, settings=cfg, deps=deps) as svc:
        run_res = svc.index(IndexingMode.INSTANT)
        bak_path = create_db_backup(repo, settings=cfg, free_bytes_fn=lambda: 50_000_000_000)
        assert run_res.parsed_files == 1
        assert bak_path.parent == db_path.parent
    assert db_path.is_file()
    assert not (repo / ".magallan").exists()

    with (
        SqliteIndexStore(repo, settings=cfg) as store,
        SqliteZoomReader(repo, settings=cfg) as zoom_reader,
    ):
        zoom = ContextZoomService(store, zoom_reader, TiktokenCounter(), settings=cfg)
        assert zoom.overview().found is True

    mcp_repo = tmp_path / "mcp_global_repo"
    (mcp_repo / "src").mkdir(parents=True)
    (mcp_repo / "src" / "svc.py").write_text("def run() -> int:\n    return 2\n", encoding="utf-8")
    with McpWorkspaceRuntime(default_root=mcp_repo) as runtime:
        runtime.configure_auto_index(
            deps_factory=lambda _r: IndexingDependencies(
                parser=_FakeCodeParser(), free_bytes_fn=lambda: 50_000_000_000
            ),
            use_global_storage=True,
            data_dir_override=data_home,
        )
        assert "Repo Overview" in runtime.get_repo_overview()
    assert not (mcp_repo / ".magallan").exists()

    local_cfg, local_rec, local_db = resolve_workspace_storage_settings(repo, use_local=True)
    assert local_cfg.index_storage_dir is None
    assert local_rec.is_local is True
    assert local_db == (repo / ".magallan" / "index.db").resolve(strict=False)


def test_cli_help_version_all_commands_and_typo_recovery() -> None:
    """Print all commands, fast/smart modes, status --live, and recover typos cleanly."""
    for argv in ([], ["help"], ["--help"], ["-h"]):
        out, err = io.StringIO(), io.StringIO()
        code = run_cli(argv, stdout=out, stderr=err)
        assert code == 0
        assert err.getvalue() == ""
        rendered = out.getvalue()
        for spec in CLI_COMMANDS:
            assert spec.name in rendered
        assert "Editor Integration (Internal)" not in rendered
        assert "serve" not in rendered
        assert "remove" in rendered
        assert "Code Exploration & Search" in rendered
        assert "Zoom " not in rendered
        assert "status [--live]" in rendered
        assert "magallan help detail" in rendered
        for zoom_cmd in (
            "overview",
            "service",
            "outline",
            "impact",
            "show",
            "search",
            "where",
            "changes",
        ):
            assert zoom_cmd in rendered

    one_out, one_err = io.StringIO(), io.StringIO()
    assert run_cli(["help", " show "], stdout=one_out, stderr=one_err) == 0
    assert "full source code of one function or class" in one_out.getvalue()
    assert "--max-tokens" in one_out.getvalue()

    idx_out, idx_err = io.StringIO(), io.StringIO()
    assert run_cli(["help", "index"], stdout=idx_out, stderr=idx_err) == 0
    assert "--mode fast|smart" in idx_out.getvalue()

    stat_out, stat_err = io.StringIO(), io.StringIO()
    assert run_cli(["help", "status"], stdout=stat_out, stderr=stat_err) == 0
    assert "--live" in stat_out.getvalue()
    assert "stream live indexing progress" in stat_out.getvalue()

    flag_help_out, flag_help_err = io.StringIO(), io.StringIO()
    assert run_cli(["status", "--help"], stdout=flag_help_out, stderr=flag_help_err) == 0
    assert flag_help_out.getvalue() == stat_out.getvalue()
    assert flag_help_err.getvalue() == ""


def test_cli_detail_version_and_typo_recovery() -> None:
    """Verify help detail, version output, --help flag on subcommands, and typos."""
    short_help_out, short_help_err = io.StringIO(), io.StringIO()
    assert run_cli(["search", "-h"], stdout=short_help_out, stderr=short_help_err) == 0
    assert "--explain" in short_help_out.getvalue()

    search_out, search_err = io.StringIO(), io.StringIO()
    assert run_cli(["help", "search"], stdout=search_out, stderr=search_err) == 0
    assert "--explain" in search_out.getvalue()

    detail_out, detail_err = io.StringIO(), io.StringIO()
    assert run_cli(["help", "detail"], stdout=detail_out, stderr=detail_err) == 0
    detail_text = detail_out.getvalue()
    assert "Detailed Command Reference" in detail_text
    assert "--live" in detail_text
    assert "--explain" in detail_text
    assert "--dry-run" in detail_text

    ver_out, ver_err = io.StringIO(), io.StringIO()
    assert run_cli(["version"], stdout=ver_out, stderr=ver_err) == 0
    assert "languages=118" in ver_out.getvalue()
    assert "indexes=" in ver_out.getvalue()

    typo_out, typo_err = io.StringIO(), io.StringIO()
    assert run_cli(["indxe"], stdout=typo_out, stderr=typo_err) == 2
    assert "Did you mean 'index'?" in typo_err.getvalue()

    help_typo_out, help_typo_err = io.StringIO(), io.StringIO()
    assert run_cli(["help", "shw"], stdout=help_typo_out, stderr=help_typo_err) == 2
    assert "Did you mean 'show'?" in help_typo_err.getvalue()

    planned_out, planned_err = io.StringIO(), io.StringIO()
    assert run_cli(["overview"], stdout=planned_out, stderr=planned_err) == 2
    assert "Unknown or unavailable command 'magallan overview'" in planned_err.getvalue()
