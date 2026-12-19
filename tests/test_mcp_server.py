"""End-to-end and edge-case tests for Step 8.1 FastMCP server and workspace guards."""

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp.server.fastmcp.exceptions import ToolError

from magallan.adapters.embeddings import FastEmbedAdapter
from magallan.adapters.mcp import (
    MAGALLAN_MCP_INSTRUCTIONS,
    configure_stdio_streams,
    create_mcp_server,
)
from magallan.app import (
    IndexingDependencies,
    IndexingService,
    McpWorkspaceRuntime,
    resolve_safe_codebase_root,
)
from magallan.config import load_settings
from magallan.domain.contracts import RerankCandidate, RerankResult
from magallan.domain.indexing import (
    IndexingMode,
    clamp_mcp_max_tokens,
    is_dangerous_broad_root,
    validate_mcp_relative_path,
)
from magallan.errors import ConfigurationError
from tests.test_multicore_and_gpu_burst import _ConfigurableEmbedBackend, _FakeCodeParser

EXPECTED_TOOLS = {
    "get_repo_overview",
    "get_skeleton",
    "get_symbol_deps",
    "get_symbol",
    "search_code",
    "get_recent_changes",
    "index_status",
}


class _FakeReranker:
    @property
    def model_name(self) -> str:
        return "fake-reranker"

    @property
    def max_tokens(self) -> int:
        return 192

    def rerank(
        self,
        query: str,
        candidates: Any,
        top_k: int | None = None,
    ) -> tuple[RerankResult, ...]:
        _ = (query, top_k)
        return tuple(
            RerankResult(
                candidate_id=cand.candidate_id,
                rerank_score=0.95 - idx * 0.05,
                rank=idx + 1,
            )
            for idx, cand in enumerate(candidates)
            if isinstance(cand, RerankCandidate)
        )

    def is_loaded(self) -> bool:
        return False

    def close(self) -> None:
        return None


def _extract_text(call_result: Any) -> str:
    blocks = call_result[0] if isinstance(call_result, tuple) else call_result
    return "\n".join(getattr(block, "text", str(block)) for block in blocks)


def _write_sample_repo(repo_dir: Path, fn_a: str, fn_b: str) -> None:
    (repo_dir / "src").mkdir(parents=True, exist_ok=True)
    (repo_dir / "tests").mkdir(parents=True, exist_ok=True)
    (repo_dir / "src" / "billing.py").write_text(
        f"class BaseGateway:\n    pass\n\n\n"
        f"class PaymentService(BaseGateway):\n    def {fn_a}(self) -> int:\n"
        f"        return {fn_b}()\n\n\n"
        f"def {fn_b}() -> int:\n    return 42\n",
        encoding="utf-8",
    )
    (repo_dir / "tests" / "test_billing.py").write_text(
        f"from billing import {fn_b}\n\n\ndef test_flow() -> None:\n    assert {fn_b}() == 42\n",
        encoding="utf-8",
    )


def test_broad_root_and_path_traversal_guards(tmp_path: Path) -> None:
    """Block broad personal/system roots, allow Desktop subfolders, and clamp inputs."""
    home = tmp_path / "Users" / "dev"
    desktop_repo = home / "Desktop" / "MyRepo"
    desktop_repo.mkdir(parents=True)
    (home / "OneDrive" / "Desktop").mkdir(parents=True)

    for bad_root in (home, home / "Desktop", home / "Downloads", home / "OneDrive" / "Desktop"):
        blocked, _reason = is_dangerous_broad_root(bad_root, home_dir=home)
        assert blocked is True
    assert is_dangerous_broad_root(desktop_repo, home_dir=home)[0] is False
    assert clamp_mcp_max_tokens(None) == 3000
    assert clamp_mcp_max_tokens(-10) == 256
    assert clamp_mcp_max_tokens(99999) == 32000
    assert clamp_mcp_max_tokens(1200) == 1200
    assert clamp_mcp_max_tokens(True) == 3000

    assert validate_mcp_relative_path("src\\app.py") == "src/app.py"
    for bad_rel in ("../secret.py", "a\x00b", "", "."):
        with pytest.raises(ValueError, match="Path must"):
            validate_mcp_relative_path(bad_rel)

    junk_dir = tmp_path / "vacation_photos"
    junk_dir.mkdir()
    (junk_dir / "beach.png").write_bytes(b"PNG")
    settings = load_settings()
    with pytest.raises(ConfigurationError, match="not contain a recognized repository"):
        resolve_safe_codebase_root(junk_dir, settings=settings, home_dir=tmp_path)


def test_mcp_zero_cli_auto_instant_index_and_large_repo_shield(tmp_path: Path) -> None:
    """Ask before indexing by default in MCP, and guard oversized repos when opted in."""
    small_repo = tmp_path / "fresh_repo"
    _write_sample_repo(small_repo, "charge_card", "validate_card")

    parser = _FakeCodeParser()
    with McpWorkspaceRuntime(default_root=small_repo) as ask_rt:
        ask_rt.configure_auto_index(
            max_files=50,
            deps_factory=lambda _r: IndexingDependencies(
                parser=parser, free_bytes_fn=lambda: 50_000_000_000
            ),
        )
        status_text = ask_rt.index_status()
        assert "Not indexed yet" in status_text
        assert "ask the user" in status_text
        prompt_text = ask_rt.get_repo_overview()
        assert "Do NOT run indexing automatically" in prompt_text
        assert "Fast Mode" in prompt_text
        assert "Smart Mode" in prompt_text
        assert "--local" not in prompt_text
        assert "--plan" not in prompt_text
        assert "Not indexed yet" in ask_rt.index_status()

    with McpWorkspaceRuntime(default_root=small_repo) as runtime:
        runtime.configure_auto_index(
            max_files=50,
            allow_auto_index=True,
            deps_factory=lambda _r: IndexingDependencies(
                parser=parser, free_bytes_fn=lambda: 50_000_000_000
            ),
        )
        assert "Repo Overview" in runtime.get_repo_overview()
        assert "Instant Mode" in runtime.index_status()

    capped_repo = tmp_path / "capped_repo"
    _write_sample_repo(capped_repo, "alpha_fn", "beta_fn")
    (capped_repo / "src" / "extra.py").write_text(
        "def extra() -> int:\n    return 1\n", encoding="utf-8"
    )
    with McpWorkspaceRuntime(default_root=capped_repo) as capped_rt:
        capped_rt.configure_auto_index(max_files=1, allow_auto_index=True)
        notice = capped_rt.get_repo_overview()
        assert "exceeds MCP auto-index cap 1" in notice


def test_mcp_fastmcp_all_seven_tools_and_multi_repo_isolation(tmp_path: Path) -> None:
    """Exercise all 7 FastMCP tools across all 8 zoom levels and two isolated repos."""
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    _write_sample_repo(repo_a, "charge_card", "validate_card")
    _write_sample_repo(repo_b, "render_pdf", "encode_pdf")

    ai_loads = {"embed": 0, "rerank": 0}

    def _build_embed(cfg: Any) -> FastEmbedAdapter:
        ai_loads["embed"] += 1
        return FastEmbedAdapter(cfg)

    def _build_rerank(_cfg: Any) -> _FakeReranker:
        ai_loads["rerank"] += 1
        return _FakeReranker()

    with McpWorkspaceRuntime(
        default_root=repo_a,
        embedder_builder=_build_embed,
        reranker_builder=_build_rerank,
    ) as runtime:
        runtime.configure_auto_index(
            allow_auto_index=True,
            deps_factory=lambda _r: IndexingDependencies(
                parser=_FakeCodeParser(), free_bytes_fn=lambda: 50_000_000_000
            ),
        )
        server = create_mcp_server(runtime)
        assert server.instructions == MAGALLAN_MCP_INSTRUCTIONS

        async def _verify_tools() -> None:
            tools = await server.list_tools()
            assert {tool.name for tool in tools} == EXPECTED_TOOLS
            assert "Repo Overview" in _extract_text(await server.call_tool("get_repo_overview", {}))
            assert "Folder Overview" in _extract_text(
                await server.call_tool("get_repo_overview", {"path": "src"})
            )
            assert "src/billing.py" in _extract_text(
                await server.call_tool("get_skeleton", {"file_path": "src/billing.py"})
            )
            assert "validate_card" in _extract_text(
                await server.call_tool(
                    "get_symbol_deps", {"symbol_name": "validate_card", "direction": "impact"}
                )
            )
            assert "def charge_card" in _extract_text(
                await server.call_tool("get_symbol", {"symbol_name": "billing"})
            )
            assert "billing" in _extract_text(
                await server.call_tool("search_code", {"query": "billing"})
            )
            assert "Locations" in _extract_text(
                await server.call_tool("search_code", {"query": "billing", "locations_only": True})
            )
            assert "Changes" in _extract_text(await server.call_tool("get_recent_changes", {}))
            assert "encode_pdf" not in _extract_text(await server.call_tool("index_status", {}))
            assert "render_pdf" in _extract_text(
                await server.call_tool(
                    "search_code", {"query": "billing", "workspace_root": str(repo_b)}
                )
            )

        anyio.run(_verify_tools)
        assert ai_loads == {"embed": 0, "rerank": 0}


def test_mcp_lazy_ai_errors_and_stdio_stream_safety(tmp_path: Path) -> None:
    """Load AI models lazily only with vectors, isolate errors, and log to stderr."""
    repo = tmp_path / "ai_repo"
    _write_sample_repo(repo, "pay_invoice", "verify_token")
    deps = IndexingDependencies(
        parser=_FakeCodeParser(),
        embedder_factory=lambda cfg, _p: FastEmbedAdapter(
            cfg, model_factory=lambda **_m: _ConfigurableEmbedBackend()
        ),
        free_bytes_fn=lambda: 50_000_000_000,
    )
    with IndexingService(repo, deps=deps) as idx_svc:
        idx_svc.index(IndexingMode.SHORT_CARD_AI)

    ai_loads = {"embed": 0, "rerank": 0}

    def _build_embed(cfg: Any) -> FastEmbedAdapter:
        ai_loads["embed"] += 1
        return FastEmbedAdapter(cfg, model_factory=lambda **_m: _ConfigurableEmbedBackend())

    def _build_rerank(_cfg: Any) -> _FakeReranker:
        ai_loads["rerank"] += 1
        return _FakeReranker()

    with McpWorkspaceRuntime(
        default_root=repo,
        embedder_builder=_build_embed,
        reranker_builder=_build_rerank,
    ) as runtime:
        assert ai_loads == {"embed": 0, "rerank": 0}
        assert "Short-Card AI ready" in runtime.index_status()
        assert "Skeleton" in runtime.get_skeleton("src/billing.py")
        assert ai_loads == {"embed": 0, "rerank": 0}
        assert "billing" in runtime.search_code("billing")
        assert ai_loads == {"embed": 1, "rerank": 1}

        server = create_mcp_server(runtime)

        async def _check_errors() -> None:
            with pytest.raises(ToolError):
                await server.call_tool("search_code", {"query": "   "})
            with pytest.raises(ToolError):
                await server.call_tool("get_skeleton", {"file_path": "../escape.py"})
            with pytest.raises(ToolError):
                await server.call_tool(
                    "get_symbol_deps", {"symbol_name": "billing", "direction": "bogus"}
                )

        anyio.run(_check_errors)

    configure_stdio_streams()
    root_handlers = logging.getLogger().handlers
    assert all(
        getattr(h, "stream", None) is sys.stderr for h in root_handlers if hasattr(h, "stream")
    )


def test_mcp_stdio_subprocess_jsonrpc_handshake(tmp_path: Path) -> None:
    """Verify real stdio subprocess speaks clean JSON-RPC initialize and tools/list frames."""
    repo = tmp_path / "stdio_repo"
    _write_sample_repo(repo, "alpha", "beta")
    init_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1.0"},
            },
        }
    )
    inited_note = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
    list_req = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    with subprocess.Popen(
        [sys.executable, "-m", "magallan", "serve", "--workspace", str(repo)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ) as proc:
        assert proc.stdin is not None
        assert proc.stdout is not None
        proc.stdin.write(f"{init_req}\n")
        proc.stdin.flush()
        init_msg = json.loads(proc.stdout.readline())
        assert init_msg.get("id") == 1
        assert "result" in init_msg
        proc.stdin.write(f"{inited_note}\n{list_req}\n")
        proc.stdin.flush()
        tools_msg = json.loads(proc.stdout.readline())
        proc.stdin.close()
        proc.wait(timeout=15)
        assert proc.returncode == 0
        assert {tool["name"] for tool in tools_msg["result"]["tools"]} == EXPECTED_TOOLS
