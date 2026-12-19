# Magallan Plugin for Claude Code

Zero-setup, 100% local code indexer and token-packing MCP plugin across **118 programming languages** — cutting prompt tokens by up to ~85%.

## 1-Command Installation in Claude Code

Once published to GitHub:

```bash
claude plugin marketplace add 23g-srihari/Magallan
claude plugin install magallan-mcp@magallan
```

Or test locally directly from a cloned repo:

```bash
claude --plugin-dir ./packages/claude-plugin
```

## Included Capabilities

- **MCP Server (`magallan`):** Automatically wires all 7 Magallan code intelligence tools (`get_repo_overview`, `get_skeleton`, `get_symbol_deps`, `get_symbol`, `search_code`, `get_recent_changes`, `index_status`) via `npx -y magallan-mcp@0.1.0 serve`.
- **8-Zoom Workflow Skill (`magallan`):** Guides Claude Code to use collapsed outlines and exact AST symbols before reading whole files.
- **Slash Commands:** `/magallan-mcp:overview` and `/magallan-mcp:doctor`.
