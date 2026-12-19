# Magallan for Zed

Zero-setup, 100% local code indexer and token-packing **MCP Context Server** across **118 programming languages** — integrated directly into Zed's Agent Panel.

## What It Provides

- **All 7 Magallan MCP Tools in Zed Agent:**
  - `get_repo_overview` (Zoom 1 & 2)
  - `get_skeleton` (Zoom 3 — ~85% fewer tokens than raw file reads)
  - `get_symbol_deps` (Zoom 4 — callers, dependencies, subclasses & tests)
  - `get_symbol` (Zoom 5 — exact function/class source)
  - `search_code` (Zoom 6 & 7 — hybrid search + exact `file:line` lookup)
  - `get_recent_changes` (Zoom 8 — git diffs mapped to symbols & tests)
  - `index_status` (index health, mode, and alerts)
- **Zero-Config Startup:** Automatically detects `magallan` on your `PATH`, or provisions `magallan-mcp` seamlessly via Zed's managed Node/npm runtime.

## Optional Settings (`settings.json`)

```json
{
  "context_servers": {
    "magallan": {
      "settings": {
        "executable_path": "",
        "use_local_storage": false
      }
    }
  }
}
```
