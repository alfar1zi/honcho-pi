# Setup

## 1. Install the engine

```
pip install omp-memory
```

Zero runtime dependencies. Python 3.10 or newer. It creates one SQLite file,
mode 0600, at `~/.omp/memory/memory.db` unless `OMP_MEMORY_DB` says otherwise.

## 2. Check it

```
omp-memory doctor
```

Expect: `fts5_available True`, `fts_in_sync True`, `quick_check True`,
`db_private True`. If `quick_check` is false, stop and tell the user; the file
needs `omp-memory repair`.

## 3. Register the server

Claude Code, project scope, in `.mcp.json` at the repository root:

```json
{"mcpServers": {"omp-memory": {"command": "omp-memory-mcp", "args": []}}}
```

Cursor, in `~/.cursor/mcp.json`, same shape.

Any other MCP client: run `omp-memory-mcp` as a stdio command with no arguments.

## 4. Prove the round trip

```
omp-memory capture --task "wire up memory" --outcome "server answered" --confidence 0.7
omp-memory search "wire up memory"
```

The first command prints an id. The second prints it back. If the second prints
`no matches`, the store is not the one the server reads; compare `db_path` from
`doctor` with `OMP_MEMORY_DB`.

## 5. Optional: the graph view

```
omp-memory overview
```

Serves a local page at `127.0.0.1:4173` showing records and their links. Writes
from the page need a per-process token that the server injects into the HTML,
and requests from another origin are refused.

## Uninstall

Delete the database file and remove the MCP entry. The package leaves nothing
else behind: `pip uninstall omp-memory`.
