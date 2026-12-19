# Changelog

## 0.1.1

- Added modal confirmation before `#magallan_index` runs (choose **Index Fast** or **Index Smart (Local AI)**) and disabled silent MCP auto-indexing by default.
- Added full `init` / `doctor` / `uninit` support for **OpenAI Codex** (`config.toml` + `AGENTS.md`), **Kiro**, and **Trae**.
- Added cached grammar offline fallback and cleaner ask-first prompts (AppData automatic by default).

## 0.1.0

- Initial release of **Magallan — Local AI Code Map & MCP** for VS Code, Cursor, Windsurf, Antigravity, Kiro, and Trae.
- Live Status Bar badge and 3-section Activity Bar Sidebar (`Index Status`, `Quick Actions`, `Care & Connections`).
- Native MCP server auto-registration (`vscode.lm`) + `magallan init` fallback for Open VSX editors.
- Zero-Python `uv` + AppData runtime auto-setup option alongside `PATH` / `pip` / `npx` discovery.
- Interactive Zoom 1–8 code exploration, Fast/Smart mode picker, Watch mode runner, Low-SSD/Pause alerts, Doctor, Compact, Backup, Restore, and Rebuild.
