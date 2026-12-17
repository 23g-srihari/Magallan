# Magallan — Local AI Code Map & MCP

Zero-setup, 100% local code indexer and token-packing MCP server across **118 programming languages** — built for **VS Code**, **Cursor**, **Windsurf**, **Antigravity**, **Kiro**, and **Trae**.

## Features

- **Save Up to ~85% of AI Tokens:** Serves collapsed file outlines (`...`), exact function/class bodies, and caller impact graphs via MCP instead of dumping whole files.
- **1-Click Sidebar & Status Bar:** Monitor index health, Fast vs Smart AI mode, file counts, backups, and alerts right from the Activity Bar and bottom Status Bar.
- **Fast Mode & Smart Local AI Mode:** Index in seconds with zero AI wait (`--mode fast`), or enable local ONNX embeddings + reranking (`--mode smart`) with zero cloud API keys.
- **8 Zoom Levels + `$0.00` Auto-Router:** Ask questions in plain English (`"who calls verify_token"`, `"what changed recently"`) directly from the Command Palette or Sidebar.
- **Zero-Python 1-Click Runtime Setup:** Automatically detects `magallan` on `PATH` / AppData / `npx`, or sets up an isolated AppData runtime via `uv` even if Python isn't installed yet.
- **Zero Repo Mess:** Indexes stay safely in your OS AppData folder by default unless you enable `magallan.useLocalStorage`.

## Quick Start

1. Install this extension and open any code repository.
2. Click the **Magallan** icon in the Activity Bar (or the Status Bar badge) and choose **Index Workspace** (`Fast` or `Smart`).
3. Your AI assistant is connected automatically via MCP (or click **Connect AI Editor MCP (init)** for Cursor / Windsurf / Antigravity workspace wiring).

## Extension Settings

- `magallan.executablePath`: Optional custom path to the `magallan` binary.
- `magallan.useLocalStorage`: Store `.magallan/index.db` inside the repository instead of global AppData.
- `magallan.autoWatchOnOpen`: Auto-start live `magallan watch` for already-indexed workspaces.
- `magallan.promptUnindexedWorkspace`: Show a one-time onboarding prompt on unindexed repos.

## Issues & Feedback

Report bugs or request features at [GitHub Issues](https://github.com/23g-srihari/Magallan/issues) with the output of `magallan version` and **Magallan: Run Health Check (Doctor)**.
