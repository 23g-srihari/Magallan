"""Tests for magallan doctor 6-point health checks, backup-only state, and failure guards."""

import io
import json
from pathlib import Path
from typing import Any

from magallan.adapters.storage import resolve_workspace_storage_settings
from magallan.app import DoctorCommandOptions, run_workspace_doctor
from magallan.cli.app import run_cli
from magallan.domain.indexing import DoctorCheckStatus


def _cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    code = run_cli(argv, stdout=out, stderr=err, stdin=io.StringIO(""))
    return code, out.getvalue(), err.getvalue()


def test_doctor_unindexed_backup_only_healthy_and_json(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Handle unindexed, backup-only after remove --keep-backup, healthy DB, and JSON."""
    data_home = tmp_path / "appdata"
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(data_home))
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "main.py").write_text(
        "def hello() -> int:\n    return 1\n", encoding="utf-8"
    )

    assert _cli(["doctor", "--workspace", str(tmp_path / "missing_repo")])[0] == 2

    unindexed_code, unindexed_out, _ = _cli(["doctor", "--workspace", str(repo_root)])
    assert unindexed_code == 0
    assert "Not indexed yet" in unindexed_out
    assert "All 118 supported languages ready" in unindexed_out
    assert "symbols" not in unindexed_out.lower()
    assert not data_home.exists()

    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0
    assert _cli(["backup", "--workspace", str(repo_root)])[0] == 0
    assert _cli(["remove", "--keep-backup", "--yes", "--workspace", str(repo_root)])[0] == 0

    bak_only_code, bak_only_json, _ = _cli(["doctor", "--workspace", str(repo_root), "--json"])
    assert bak_only_code == 0
    bak_payload = json.loads(bak_only_json)
    assert len(bak_payload["checks"]) == 6
    db_check = next(item for item in bak_payload["checks"] if item["key"] == "db")
    assert db_check["status"] == "warn"
    assert "magallan restore" in db_check["advice"]

    assert _cli(["restore", "--workspace", str(repo_root)])[0] == 0
    healthy_code, healthy_out, _ = _cli(["doctor", "--workspace", str(repo_root)])
    assert healthy_code == 0
    assert "Healthy" in healthy_out


def test_doctor_corrupt_db_low_ssd_and_tight_ram_alerts(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Fail cleanly on corrupt DB or < 500 MB SSD, and warn on tight SSD/RAM."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "warn_repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "app.py").write_text("def run() -> int:\n    return 1\n", encoding="utf-8")
    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0

    tight_outcome = run_workspace_doctor(
        DoctorCommandOptions(
            workspace_root=repo_root,
            free_bytes_fn=lambda: 1_000_000_000,
            memory_info_fn=lambda: (400_000_000, 8_000_000_000),
        )
    )
    assert tight_outcome.status == DoctorCheckStatus.WARN
    checks_by_key = {item.key: item for item in tight_outcome.checks}
    assert checks_by_key["ssd"].status == DoctorCheckStatus.WARN
    assert checks_by_key["system"].status == DoctorCheckStatus.WARN

    low_ssd_outcome = run_workspace_doctor(
        DoctorCommandOptions(
            workspace_root=repo_root,
            free_bytes_fn=lambda: 10_000_000,
            memory_info_fn=lambda: (4_000_000_000, 8_000_000_000),
        )
    )
    assert low_ssd_outcome.status == DoctorCheckStatus.FAIL
    assert low_ssd_outcome.fail_count == 1

    _, _, db_path = resolve_workspace_storage_settings(repo_root, use_local=False)
    db_path.write_bytes(b"corrupt")
    corrupt_code, corrupt_out, _ = _cli(["doctor", "--workspace", str(repo_root)])
    assert corrupt_code == 1
    assert "[FAIL]" in corrupt_out
    assert "magallan rebuild" in corrupt_out
