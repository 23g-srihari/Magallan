# Magallan (`magallan-mcp`)

A fast, 100% local code map for your AI coding tools and terminal across **118 languages** — jump straight to exact functions, callers, and lines while saving up to ~85% of your AI tokens.

## Installation & Usage

```bash
# Install globally
npm install -g magallan-mcp

# Or run directly with npx (no global install needed)
npx -y magallan-mcp init
npx -y magallan-mcp index
npx -y magallan-mcp doctor
```

Once installed, you can use `magallan` or `magallan-mcp` from any project folder:

```bash
magallan init                    # Connect VS Code, Cursor, Windsurf, Kiro, Trae, Zed, Claude, Codex, Antigravity, OpenCode, Gemini CLI
magallan index                   # Index the repository (Fast Mode or Smart Local AI Mode)
magallan "how does auth work"    # Ask plain-English questions via the $0.00 CLI Auto-Router
magallan overview                # Zoom 1: Repository overview
magallan outline src/app.py      # Zoom 3: File skeleton (~85% fewer tokens)
magallan impact my_func          # Zoom 4: Callers, dependencies & covering tests
magallan show my_func            # Zoom 5: Exact source body within token budget
magallan where HTTP_429          # Zoom 7: Exact file:line locations
magallan changes                 # Zoom 8: Recent git edits & impacted tests
```

## Requirements

- **Node.js** `18+`
- **Python** `3.11+` (used automatically inside an isolated Magallan AppData virtual environment so your global Python stays clean)

On first run, if `magallan` is not already installed on your `PATH`, this launcher automatically provisions `magallan-mcp` inside your OS AppData folder (logging setup output only to `stderr` so `magallan serve` MCP JSON-RPC `stdout` remains completely clean).

## License

MIT — see [LICENSE](LICENSE).
