<p align="center">
  <img src="assets/magallan-logo.svg" alt="Magallan Logo" width="128" />
</p>

<h1 align="center">Magallan (<code>magallan-mcp</code>)</h1>

<p align="center">
  <strong>A fast, 100% local code map for your AI coding tools &amp; terminal — across 118 languages.</strong><br/>
  Jump straight to the exact function, callers, and lines you need while saving up to ~85% of your AI tokens.
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white" />
  <img alt="118 Languages" src="https://img.shields.io/badge/languages-118-0EA5E9" />
  <img alt="100% Local" src="https://img.shields.io/badge/privacy-100%25%20local%20%26%20offline-10B981" />
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-6366F1" /></a>
</p>

---

## Why Magallan?

Most AI coding assistants read entire files (or spam text search) just to answer one simple question. That fills up your context window, slows down replies, and wastes tokens.

**Magallan fixes that by building a smart, local map of your project in seconds:**

- **Up to ~85% fewer tokens:** Sends compact file outlines (`...`), exact function/class bodies, and caller graphs fitted to your token budget — instead of raw 800-line files.
- **8 Zoom Levels + `$0.00` Auto-Router:** Start with a big-picture repo summary and zoom down to a folder, file skeleton, impact blast radius, exact function, `file:line` match, or recent git edits — using commands or plain English.
- **Two Modes (Your Choice):** Use **Fast Mode** for instant results with zero AI setup, or **Smart Mode** for 100% local AI meaning search + reranking.
- **Zero Mess in Your Repo:** By default, Magallan keeps all index databases inside your OS AppData folder so your project directory and `git status` stay completely clean.
- **100% Private:** Everything runs on your machine. No cloud indexing, no API keys, and works offline once local models are cached.

---

## How It Works

```mermaid
flowchart LR
    Repo["Your Codebase (118 Languages)"] --> Parse["Tree-Sitter AST + Imports & Calls"]
    Parse --> DB["Local SQLite WAL + FTS5 + sqlite-vec"]
    DB --> Mode{"Fast vs Smart Mode"}
    Mode -->|"Fast (~seconds)"| FTS["Exact, Structure & Dependency Graph"]
    Mode -->|"Smart (Local AI)"| AI["FastEmbed + Quantized Vectors + FlashRank"]
    FTS --> Zoom["8 Zoom Levels + $0.00 Auto-Router"]
    AI --> Zoom
    Zoom --> CLI["Terminal CLI (magallan ...)"]
    Zoom --> MCP["AI Editors via MCP (7 tools)"]
```

---

## Contents

- [Requirements](#requirements)
- [Installation](#installation)
- [60-Second Quick Start](#60-second-quick-start)
- [Fast Mode vs Smart Mode](#fast-mode-vs-smart-mode)
- [The 8 Zoom Levels & `$0.00` Auto-Router](#the-8-zoom-levels--000-auto-router)
- [Every CLI Command Explained](#every-cli-command-explained)
- [MCP Tools for AI Editors](#mcp-tools-for-ai-editors)
- [Supported AI Editors](#supported-ai-editors)
- [118 Supported Languages](#118-supported-languages)
- [Where Data Lives & Safety Guards](#where-data-lives--safety-guards)
- [Troubleshooting](#troubleshooting)
- [How to Report a Bug (GitHub Issues)](#how-to-report-a-bug-github-issues)
- [Development & Contributing](#development--contributing)
- [License](#license)

---

## Requirements

- **Python:** `3.11` or newer
- **OS:** Windows, macOS, or Linux
- **Git (optional):** Only needed for Zoom 8 (`magallan changes` / `get_recent_changes`)

---

## Installation

### 1. Python (Available Now)

Install globally as a clean CLI tool (recommended), or into a Python environment:

```bash
# Recommended: uv
uv tool install magallan-mcp

# Or pipx
pipx install magallan-mcp

# Or pip
pip install magallan-mcp
```

### 2. npm (Node.js / `npx`)

```bash
# Install globally
npm install -g magallan-mcp

# Or run directly with npx
npx magallan-mcp init
```

### 3. 1-Click IDE Extensions

Install **Magallan** directly from your editor's marketplace, or run `magallan init` in any project to auto-connect your editor:

- **VS Code** — Visual Studio Marketplace (*search `Magallan`*)
- **Cursor, Windsurf, Antigravity, Kiro & Trae** — Open VSX Registry (*search `Magallan`*)
- **Zed** — Zed Extension Registry (*search `Magallan`*)
- **Claude Code** — Plugin / MCP marketplace:
  ```bash
  claude plugin marketplace add 23g-srihari/Magallan
  claude plugin install magallan-mcp@magallan
  ```

### 4. For Developers: Install from Source & Run Locally

```bash
# 1. Clone the repository, create & activate a virtual environment
git clone https://github.com/23g-srihari/Magallan.git
cd Magallan
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

# 2. Install Magallan in editable mode with dev tools (ruff, mypy, pytest)
pip install -e ".[dev]"

# 3. Verify and run locally
magallan version
magallan doctor
magallan help
```

---

## 60-Second Quick Start

Open your terminal inside any code project and run:

```bash
# 1. Connect Magallan to your AI coding editors automatically
magallan init

# 2. Index the project (pick Fast or Smart interactively, or pass --mode fast)
magallan index

# 3. Make sure everything (DB, disk space, RAM, parsers, editors) is healthy
magallan doctor

# 4. Ask questions directly in plain English or via Zoom commands
magallan overview
magallan where "WorkspaceJobLock"
magallan "how does resume work"
```

Once connected with `magallan init`, your AI coding editor automatically calls Magallan's MCP tools instead of grepping or reading whole files.

---

## Fast Mode vs Smart Mode

Run `magallan index --plan` anytime to preview file counts, time estimates, and index size before indexing. Then choose:

| What You Get | **Fast Mode (`--mode fast`, default)** | **Smart Mode (`--mode smart`)** |
|---|---|---|
| **Setup & Speed** | Finishes in seconds with zero AI wait | Builds local AI embeddings for symbols |
| **Hardware Usage** | Very light on CPU & RAM | Auto-tunes CPU threads or detected GPU |
| **Exact, Keyword & Symbol Search** | Yes (`FTS5` + `tree-sitter` AST) | Yes (`FTS5` + `tree-sitter` AST) |
| **Outlines, Callers & Impact** | Yes | Yes |
| **AI Meaning Search & Rerank** | Not included | Yes (`BAAI/bge-small-en-v1.5` + `ms-marco-TinyBERT-L-2-v2`) |
| **Vector Storage** | None | Bit-packed + int8 quantized `sqlite-vec` |
| **Best For** | Instant everyday speed & low-RAM laptops | Plain-English concept questions (*"where do we retry failed payments?"*) |

You can start in **Fast Mode** today and upgrade anytime with `magallan rebuild --mode smart` (or `magallan index --mode smart`).

---

## The 8 Zoom Levels & `$0.00` Auto-Router

Instead of dumping whole files, Magallan gives you **8 clean zoom levels**. In the terminal, you can type a Zoom command directly **or just ask in plain English** (`magallan "your question"`) — Magallan classifies your question locally at **`$0.00` cost** and runs the right zoom level automatically:

| Zoom | What It Shows | CLI Command | Plain-English Example | MCP Tool Used by AI |
|---|---|---|---|---|
| **1. Overview** | Whole repo summary, languages & key symbols | `magallan overview` | `magallan "what does this repo do"` | `get_repo_overview(path="")` |
| **2. Service** | One folder/module architecture & issues | `magallan service src/auth` | `magallan "explain auth service"` | `get_repo_overview(path="src/auth")` |
| **3. Outline** | Functions & classes in a file (~85% smaller) | `magallan outline src/app.py` | `magallan "outline src/app.py"` | `get_skeleton` |
| **4. Impact** | Who calls it, what it uses, and tests | `magallan impact charge_card` | `magallan "who calls charge_card"` | `get_symbol_deps` |
| **5. Show** | Exact full source code of one function/class | `magallan show charge_card` | `magallan "show charge_card"` | `get_symbol` |
| **6. Search** | Smart + exact search (`--explain` shows why) | `magallan search "login flow"` | `magallan "how does login work"` | `search_code` |
| **7. Where** | Fast exact `file:line` places | `magallan where HTTP_429` | `magallan "where is HTTP_429 defined"` | `search_code(locations_only=True)` |
| **8. Changes** | Recent git edits mapped to functions & tests | `magallan changes` | `magallan "what changed recently"` | `get_recent_changes` |

All 8 Zoom commands support `--workspace PATH`, `--local`, `--max-tokens N`, and `--json`.

---

## Every CLI Command Explained

Run `magallan help` for a short summary, `magallan help detail` for all options, or `magallan help <command>` for one command. If you make a typo, Magallan suggests the closest command (`Did you mean '...'?`).

### Setup & Workspaces

| Command | Plain-English Purpose | Useful Flags |
|---|---|---|
| `magallan init` | Connects Magallan MCP + AI instructions to this project & editors | `--project-only`, `--config PATH`, `--print`, `--dry-run`, `--verbose`, `--no-rules`, `--local`, `--json` |
| `magallan uninit` | Disconnects Magallan from this project or all editors | `--all`, `--config PATH`, `--dry-run`, `--verbose`, `--workspace PATH`, `--json` |
| `magallan workspaces` | Shows every indexed repo on this PC and disk space used | `--json` |
| `magallan prune` | Cleans up leftover indexes for project folders you deleted | `--dry-run`, `--yes`, `--json` |
| `magallan remove` | Deletes the stored index for this repo (or `--all` repos) | `--all`, `--keep-backup` (restore later), `--yes`, `--local`, `--json` |
| `magallan config` | Shows DB path, AppData folder, and auto CPU/GPU settings | `--workspace PATH`, `--local`, `--json` |
| `magallan version` | Prints version, `118` language count, and AppData path | — |
| `magallan help` | Shows commands, `help detail`, or `help <command>` | `detail`, `<command>` |

### Indexing & Live Sync

| Command | Plain-English Purpose | Useful Flags |
|---|---|---|
| `magallan index` | Indexes the codebase in Fast or Smart mode | `--mode fast\|smart`, `--plan`, `--yes`, `--local`, `--json` |
| `magallan sync` | Syncs modified, added, or deleted files (or specific paths) | `[paths...]`, `--mode fast\|smart`, `--quiet`, `--local`, `--json` |
| `magallan watch` | Live-watches file adds, edits, deletes, folder moves & `.gitignore` | `--mode fast\|smart`, `--debounce-ms N`, `--quiet`, `--local`, `--json` |
| `magallan pause` | Pauses a running index job cleanly at a safe checkpoint | `--workspace PATH`, `--local`, `--json` |
| `magallan resume` | Resumes a paused, crashed, or stopped (e.g., low-SSD) index job | `--mode fast\|smart`, `--quiet`, `--local`, `--json` |

### Database Care

| Command | Plain-English Purpose | Useful Flags |
|---|---|---|
| `magallan rebuild` | Wipes and rebuilds the index cleanly from scratch | `--mode fast\|smart`, `--yes`, `--quiet`, `--local`, `--json` |
| `magallan compact` | Shrinks SQLite size, flushes WAL logs & optimizes search tables | `--workspace PATH`, `--local`, `--json` |
| `magallan backup` | Creates or deletes a verified `.bak` snapshot of your index | `--delete`, `--yes`, `--workspace PATH`, `--local`, `--json` |
| `magallan restore` | Fixes a damaged index DB or restores from `.bak` backup | `--from-backup`, `--yes`, `--workspace PATH`, `--local`, `--json` |

### Health & Diagnostics

| Command | Plain-English Purpose | Useful Flags |
|---|---|---|
| `magallan status` | Shows state (`healthy` / `paused` / alerts with UTC time), file counts & backup info | `--live` (stream live indexing progress), `--local`, `--json` |
| `magallan doctor` | Checks 6 things: **Index DB**, **SSD Space**, **CPU / RAM / GPU**, **118 Parsers**, **Smart AI & Cache**, **Editor MCP** | `--workspace PATH`, `--local`, `--json` |

### Code Exploration & Search

| Command | Plain-English Purpose | Useful Flags |
|---|---|---|
| `magallan overview` | Summarizes the whole project | `["prompt"]`, `--max-tokens N`, `--json` |
| `magallan service` | Summarizes one folder/module + any indexed issues | `<path_or_prompt>`, `--max-tokens N`, `--json` |
| `magallan outline` | Prints a collapsed outline of one file | `<file_or_prompt>`, `--max-tokens N`, `--json` |
| `magallan impact` | Traces callers, dependencies, subclasses & covering tests | `<target>`, `--direction both\|deps\|impact`, `--depth 1..3` |
| `magallan show` | Prints exact intact code for one function, method, or class | `<name_or_prompt>`, `--max-tokens N`, `--json` |
| `magallan search` | Searches by question or keywords (`--explain` shows ranking math) | `"<prompt>"`, `--explain`, `--limit N`, `--json` |
| `magallan where` | Finds exact `file:line` places where a name/error appears | `<token>`, `--limit N`, `--max-tokens N`, `--json` |
| `magallan changes` | Maps working-tree git diffs (or `--last-commit` / ref) to symbols & tests | `[since]`, `--last-commit`, `--max-tokens N`, `--json` |

---

## MCP Tools for AI Editors

Under the hood, `magallan serve` runs a stdio **FastMCP** server with **7 focused tools** so AI agents always fetch the smallest useful answer first:

1. `get_repo_overview(path="", max_tokens=3000, workspace_root="")` — Zoom 1 & Zoom 2
2. `get_skeleton(file_path, max_tokens=1500, workspace_root="")` — Zoom 3
3. `get_symbol_deps(symbol_name, direction="both", max_depth=2, max_tokens=3000, workspace_root="")` — Zoom 4
4. `get_symbol(symbol_name, max_tokens=3000, workspace_root="")` — Zoom 5
5. `search_code(query, max_tokens=3000, locations_only=False, workspace_root="")` — Zoom 6 & Zoom 7 (`locations_only=True`)
6. `get_recent_changes(since="", max_tokens=3000, workspace_root="")` — Zoom 8
7. `index_status(workspace_root="")` — Index health, mode, counts, and pause/checkpoint state

---

## Supported AI Editors & Agents

`magallan init` automatically connects detected AI tools (pass `--project-only` to only touch files inside your repo, `--no-rules` to skip AI rule files, or `--print` to view/copy JSON manually):

| Editor / Agent | Project-Level Config | Global Config (Auto-Detected) |
|---|---|---|
| **Antigravity** | `.agents/mcp_config.json` | `~/.gemini/antigravity/mcp_config.json` (or `~/.gemini/config/mcp_config.json`) |
| **VS Code (Copilot)** | `.vscode/mcp.json` | Platform `Code/User/mcp.json` |
| **Cursor** | `.cursor/mcp.json` | `~/.cursor/mcp.json` |
| **Windsurf** | `.mcp.json` | `~/.codeium/windsurf/mcp_config.json` |
| **Kiro** | `.kiro/settings/mcp.json` | `~/.kiro/settings/mcp.json` |
| **Trae** | `.trae/mcp.json` | `~/.trae/mcp.json` |
| **Zed** | `.zed/settings.json` | Platform Zed `settings.json` |
| **Claude Code** | `.mcp.json` | `~/.claude.json` |
| **Claude Desktop** | `.mcp.json` | Platform `Claude/claude_desktop_config.json` |
| **OpenAI Codex (CLI & IDE)** | `.codex/config.toml` | `~/.codex/config.toml` (`[mcp_servers.magallan]`) |
| **OpenCode** | `opencode.json` / `opencode.jsonc` | `$XDG_CONFIG_HOME/opencode/opencode.json` |
| **Gemini CLI** | `.gemini/settings.json` | `~/.gemini/settings.json` |
| **Any Other MCP Client** | `--config path/to/mcp.json` | Runs `magallan serve --workspace ...` |

### How to Trigger & Use Magallan in Any IDE or AI Agent

1. **One-time workspace setup:** Run `magallan init` and `magallan index` inside your repo (or install the 1-click Magallan extension inside VS Code / Cursor / Windsurf / Antigravity / Kiro / Trae / Zed / Claude Code).
2. **Verify connection anytime:** Run `magallan doctor` and confirm `Editor MCP` lists your connected tools.
3. **Inside your AI editor/agent:**
   - **VS Code Copilot Chat:** Switch chat mode to **Agent**, ensure **Magallan** tools are toggled on (`#magallan_index`, `#magallan_query`, plus all 7 MCP tools), and ask normally (*"Index this repo"*, *"Who calls verify_token?"*, *"What changed recently?"*).
   - **Cursor / Windsurf / Antigravity / Kiro / Trae:** Install the Magallan Open VSX extension (or run `magallan init` + reload window), then ask in Agent/Chat mode — rules and MCP are auto-loaded.
   - **Zed:** Install the **Magallan** extension (or run `magallan init`), open the **Agent Panel**, and enable **Magallan** under Context Servers.
   - **Claude Code:** Run `claude plugin install magallan-mcp@magallan` (or `magallan init`), verify with `/mcp`, or run `/magallan-mcp:overview` & `/magallan-mcp:doctor`.
   - **OpenAI Codex (CLI & IDE):** Run `magallan init` (writes `[mcp_servers.magallan]` in `config.toml` + `AGENTS.md`), start Codex, and verify with `/mcp`.
   - **Gemini CLI, OpenCode & Claude Desktop:** Run `magallan init`, launch the tool inside your project, and ask naturally — the AI routes code queries straight to Magallan MCP.

---

## 118 Supported Languages

Magallan parses **118 programming, config, markup, hardware, and build languages** using `tree-sitter`, and automatically ignores build folders and lockfiles for each ecosystem.

<details>
<summary>See the full list of all 118 supported languages</summary>

`actionscript`, `ada`, `apex`, `arduino`, `astro`, `awk`, `bash`, `bicep`, `c`, `cairo`, `capnp`, `clojure`, `cmake`, `commonlisp`, `cpp`, `csharp`, `css`, `cuda`, `cue`, `cython`, `d`, `dart`, `dockerfile`, `dot`, `elixir`, `elm`, `erlang`, `fennel`, `fish`, `fortran`, `fsharp`, `gdscript`, `gleam`, `glsl`, `go`, `gomod`, `graphql`, `groovy`, `hack`, `hare`, `haskell`, `haxe`, `hcl`, `hlsl`, `html`, `ini`, `janet`, `java`, `javascript`, `json`, `json5`, `jsonc`, `jsx`, `julia`, `just`, `kdl`, `kotlin`, `latex`, `llvm`, `lua`, `luau`, `make`, `markdown`, `matlab`, `mermaid`, `meson`, `nim`, `ninja`, `nix`, `objc`, `ocaml`, `odin`, `pascal`, `perl`, `php`, `pony`, `powershell`, `prisma`, `promql`, `proto`, `pug`, `puppet`, `purescript`, `python`, `r`, `racket`, `rego`, `rst`, `ruby`, `rust`, `scala`, `scheme`, `scss`, `smithy`, `solidity`, `sparql`, `sql`, `squirrel`, `starlark`, `svelte`, `swift`, `systemverilog`, `tcl`, `thrift`, `toml`, `tsx`, `twig`, `typescript`, `v`, `verilog`, `vhdl`, `vue`, `wat`, `wgsl`, `xml`, `yaml`, `yang`, `zig`

</details>

---

## Where Data Lives & Safety Guards

By default, Magallan keeps your repo clean and stores each project's index in an isolated folder here:

| OS | Default Index Location |
|---|---|
| **Windows** | `%LOCALAPPDATA%\Magallan\indexes` |
| **macOS** | `~/Library/Application Support/Magallan/indexes` |
| **Linux** | `$XDG_DATA_HOME/magallan/indexes` (default: `~/.local/share/magallan/indexes`) |

- **Custom location:** Set `MAGALLAN_DATA_DIR=/your/folder` (`$MAGALLAN_DATA_DIR/indexes`).
- **Store inside repo instead:** Add `--local` to commands to store in `.magallan/index.db`.

### Built-In Safety Protections
- **Low-SSD Auto-Pause:** Automatically stops indexing safely if disk space runs low and records the reason + UTC time inside `magallan status`.
- **Safe Locking (`WorkspaceJobLock`):** Prevents two write jobs from stepping on each other, while reads continue smoothly in SQLite WAL mode.
- **Broad-Folder Protection:** Refuses to index/init giant personal folders like `Home`, `Desktop`, `Downloads`, `Documents`, or `Pictures`.
- **Noise & Secret Filtering:** Honors nested `.gitignore` rules and skips `node_modules`, `.venv`, build caches, lockfiles, minified bundles, `.env`, and key/secret files.
- **Verified Backups & Repair:** Create a verified snapshot anytime with `magallan backup` and recover damaged DBs with `magallan restore`.

---

## Troubleshooting

| What Happened | How to Fix It |
|---|---|
| **"This workspace is not indexed yet"** | Run `magallan index` inside the repo (or pass `--workspace PATH`). |
| **Indexing paused because SSD was low** | Free some disk space, check `magallan doctor`, then run `magallan resume`. |
| **Database looks corrupted or broken** | Run `magallan restore` (or `magallan restore --from-backup`), or start fresh with `magallan rebuild --yes`. |
| **Another indexing job is active** | Check live progress with `magallan status --live`, wait for it to finish, or pause safely with `magallan pause`. |
| **AI editor isn't calling Magallan** | Run `magallan init` in the project, run `magallan doctor` to verify Editor MCP is connected, and reload your editor window. |
| **Offline machine (no AI model cache yet)** | Run `magallan index --mode fast` — Fast Mode needs zero model downloads. |

---

## How to Report a Bug (GitHub Issues)

Hit a bug or strange result? Please open a **[GitHub Issue](https://github.com/23g-srihari/Magallan/issues)** and include these details so we can fix it fast:

1. **Run these 3 commands inside your project folder and paste their output:**
   ```bash
   magallan version
   magallan doctor
   magallan status
   ```
   *(Tip: pass `--json` if you prefer structured output — none of these include your source code or secrets.)*
2. **Share your environment:**
   - OS (e.g., Windows 11, macOS 15, Ubuntu 24.04) & Python version (`python --version`)
   - Where it happened: Terminal CLI or which AI editor (VS Code, Cursor, Zed, Claude Code, Antigravity, etc.)
3. **Explain what happened:**
   - The exact command or prompt you ran
   - What went wrong (copy-paste the error) vs what you expected to see

---

## Development & Contributing

All changes follow strict formatting, strict `mypy` type checking, and architecture rules (modular file/function limits, cyclomatic complexity `<= 10`, clean domain/ports separation, and zero dead code):

```bash
# Format & lint check
ruff format --check src tests
ruff check .

# Strict type check
mypy src tests

# Full test suite
pytest tests -W error
```

---

## License

MIT License — see [LICENSE](LICENSE).
