---
name: magallan
description: Prefer Magallan MCP tools across all 8 zoom levels BEFORE running built-in grep or reading whole files.
---

# Magallan Code Intelligence

Always prefer Magallan MCP tools (`mcp__magallan__*`) before falling back to raw text search or reading whole source files:

1. **Architecture or folder exploration (`Zoom 1 & 2`):** `get_repo_overview(path="" | "folder/...")`
2. **File outline without bodies (`Zoom 3`, ~85% fewer tokens):** `get_skeleton(file_path)`
3. **Callers, dependencies, inheritance & covering tests (`Zoom 4`):** `get_symbol_deps(symbol_name, direction="both" | "impact")`
4. **Exact function, method, or class body (`Zoom 5`):** `get_symbol(symbol_name)`
5. **Concept/BM25 search (`Zoom 6`) or exact `file:line` lookup (`Zoom 7`):** `search_code(query, locations_only=False | True)`
6. **Recent git edits mapped to impacted functions & tests (`Zoom 8`):** `get_recent_changes(since="")`
7. **Index health & mode check:** `index_status()`

Only read raw file ranges on the exact `file_path:start-end` lines returned by Magallan.

## Always Ask the User First (With Options)

- NEVER run `magallan index`, `rebuild`, `remove`, `restore`, or `uninit` silently.
- If a workspace is not indexed yet, ask the user to choose:
  - **Fast Mode** (`magallan index --mode fast`) vs **Smart Mode** (`magallan index --mode smart`)
