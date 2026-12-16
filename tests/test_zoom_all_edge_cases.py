"""Exhaustive edge-case tests for all 8 Zoom commands across 118 languages, 1-file, and git."""

import io
import json
import subprocess
from pathlib import Path
from typing import Any

from magallan.cli.app import run_cli
from magallan.domain.parsing import ALL_LANGUAGE_SPECS, get_language_spec
from tests.matrix_cases_core import CORE_MATRIX_CASES
from tests.matrix_cases_mid import MID_MATRIX_CASES
from tests.matrix_cases_secondary import SECONDARY_MATRIX_CASES

ALL_MATRIX_CASES = {**CORE_MATRIX_CASES, **MID_MATRIX_CASES, **SECONDARY_MATRIX_CASES}


def _cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    code = run_cli(argv, stdout=out, stderr=err, stdin=io.StringIO(""))
    return code, out.getvalue(), err.getvalue()


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def _sample_rel_path(lang_id: str) -> str:
    spec = get_language_spec(lang_id)
    assert spec is not None
    if spec.extensions:
        return f"langs/{lang_id}/sample{spec.extensions[0]}"
    assert spec.filenames
    return f"langs/{lang_id}/{spec.filenames[0]}"


def test_zoom_all_8_levels_across_all_118_languages_repo(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Index a single codebase with all 118 languages and verify Zoom 1-8 across every language."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    repo_root = tmp_path / "polyglot_118"
    repo_root.mkdir()
    assert len(ALL_LANGUAGE_SPECS) >= 118

    written_paths: list[tuple[str, str, tuple[str, ...]]] = []
    for spec in ALL_LANGUAGE_SPECS:
        case = ALL_MATRIX_CASES.get(spec.language)
        if case is None:
            continue
        rel_path = _sample_rel_path(spec.language)
        abs_path = repo_root / rel_path
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        abs_path.write_text(case.source, encoding="utf-8")
        written_paths.append((spec.language, rel_path, case.expected_symbols))

    assert len(written_paths) >= 118
    assert _cli(["index", "--workspace", str(repo_root), "--mode", "fast"])[0] == 0

    ov_code, ov_json, _ = _cli(
        ["overview", "--workspace", str(repo_root), "--max-tokens", "1500", "--json"]
    )
    assert ov_code == 0
    ov_payload = json.loads(ov_json)
    assert ov_payload["token_count"] <= 1500
    assert ov_payload["item_count"] >= 118

    svc_code, svc_json, _ = _cli(
        ["service", "langs", "--workspace", str(repo_root), "--max-tokens", "1200", "--json"]
    )
    assert svc_code == 0
    assert json.loads(svc_json)["token_count"] <= 1200

    for _lang_id, rel_path, expected_symbols in written_paths:
        out_code, out_json, _ = _cli(
            ["outline", rel_path, "--workspace", str(repo_root), "--max-tokens", "800", "--json"]
        )
        assert out_code == 0
        out_payload = json.loads(out_json)
        assert out_payload["token_count"] <= 800
        assert rel_path in out_payload["rendered_text"]

        if expected_symbols:
            sym = expected_symbols[0]
            assert _cli(["show", sym, "--workspace", str(repo_root), "--max-tokens", "800"])[0] == 0
            assert (
                _cli(["impact", sym, "--workspace", str(repo_root), "--max-tokens", "800"])[0] == 0
            )
            assert _cli(["where", sym, "--workspace", str(repo_root), "--limit", "5"])[0] == 0
            assert (
                _cli(["search", sym, "--workspace", str(repo_root), "--max-tokens", "800"])[0] == 0
            )


def test_zoom_1_file_root_huge_function_deleted_git_and_live_auto_router(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Verify 1-file root repo, huge multi-part functions, git deletes/renames, and auto-router."""
    monkeypatch.setenv("MAGALLAN_DATA_DIR", str(tmp_path / "appdata"))
    tiny_repo = tmp_path / "one_file"
    tiny_repo.mkdir()
    (tiny_repo / "main.py").write_text(
        "def greet_user(name: str) -> str:\n    return f'hi {name}'\n",
        encoding="utf-8",
    )
    assert _cli(["index", "--workspace", str(tiny_repo), "--mode", "fast"])[0] == 0
    assert _cli(["overview", "--workspace", str(tiny_repo)])[0] == 0
    assert _cli(["outline", "main.py", "--workspace", str(tiny_repo)])[0] == 0
    assert _cli(["show", "greet_user", "--workspace", str(tiny_repo)])[0] == 0
    assert _cli(["impact", "greet_user", "--workspace", str(tiny_repo)])[0] == 0
    assert _cli(["search", "greet_user", "--workspace", str(tiny_repo)])[0] == 0
    assert _cli(["where", "greet_user", "--workspace", str(tiny_repo)])[0] == 0

    for prompt_cmd in (
        "what does this repo do",
        "outline main.py",
        "who calls greet_user",
        "show greet_user",
        "where is greet_user",
    ):
        routed_code, _, _ = _cli([prompt_cmd, "--workspace", str(tiny_repo)])
        assert routed_code == 0

    git_repo = tmp_path / "huge_git"
    git_repo.mkdir()
    huge_body = "\n".join(f"    step_{idx} = {idx}" for idx in range(250))
    (git_repo / "huge.py").write_text(
        f"def giant_pipeline() -> int:\n{huge_body}\n    return 1\n",
        encoding="utf-8",
    )
    (git_repo / "obsolete.py").write_text("def old_fn() -> int:\n    return 0\n", encoding="utf-8")
    _git(git_repo, "init")
    _git(git_repo, "config", "user.email", "dev@example.com")
    _git(git_repo, "config", "user.name", "Dev")
    _git(git_repo, "add", ".")
    _git(git_repo, "commit", "-m", "initial")

    assert _cli(["index", "--workspace", str(git_repo), "--mode", "fast"])[0] == 0
    huge_code, huge_json, _ = _cli(
        ["show", "giant_pipeline", "--workspace", str(git_repo), "--max-tokens", "300", "--json"]
    )
    assert huge_code == 0
    assert json.loads(huge_json)["token_count"] <= 300

    (git_repo / "obsolete.py").unlink()
    chg_code, chg_out, _ = _cli(["what changed recently", "--workspace", str(git_repo)])
    assert chg_code == 0
    assert "obsolete.py" in chg_out
