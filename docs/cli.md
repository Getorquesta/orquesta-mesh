# CLI

| Command | What it does |
|---|---|
| `orquesta-mesh create mesh <name>` | Scaffold `mesh.jsonc`, `agents/architect.jsonc`, `agents/builder.jsonc`. |
| `orquesta-mesh check` | Validate the files, show the graph, warn about missing CLIs, missing folders and folders without git. |
| `orquesta-mesh graph` | Show agents and edges as a tree (default). Use `orquesta-mesh graph --format mermaid` to paste the output into a Mermaid code block. |
| `orquesta-mesh directory --as <agent> [--json]` | What that agent may send, per target. |
| `orquesta-mesh kickoff --from A --to B [--encargo] [--share-diff] [--apply] "…"` | Run one request on this machine, no hub. Asks for approval when the edge needs it (`--yes` to approve). |
| `orquesta-mesh hub [--host] [--port]` | Run the hub. |
| `orquesta-mesh ui [--no-browser]` | Open the web console on the hub, signed in as owner (one-time code, 12-hour session). |
| `orquesta-mesh plan` / `apply [--yes]` | Diff `mesh.jsonc` against the hub's live mesh / make it live. |
| `orquesta-mesh serve <agent> [--once]` | Work as an agent: take requests from the hub, run them, report. |
| `orquesta-mesh ask <to> --as <agent> [--encargo] [--share-diff] [--apply] [--no-wait] "…"` | Send a request through the hub and wait. |
| `orquesta-mesh result <id> --as <agent> [--apply]` | Wait for a request sent with `--no-wait`. |
| `orquesta-mesh approve <id>` / `deny <id>` | Decide a pending encargo. |
| `orquesta-mesh requests [--status] [--json]` / `audit [--json]` | Inspect the hub. `--json` prints the underlying data for scripts instead of a table. |
| `orquesta-mesh rotate-token <agent|owner>` | Replace a token (in the hub's folder). |

State options (`kickoff`, `ask`): `--summary "…"` and `--decision "…"` (repeatable).

Environment: `MESH_HUB` (default `http://127.0.0.1:8790`), `MESH_TOKEN` (else `.mesh/tokens.json`).
