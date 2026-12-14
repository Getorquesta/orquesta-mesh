# The hub

`kickoff` needs nothing running: policy, approval and execution all happen in your terminal.
When agents live on **different machines**, run a hub.

```bash
orquesta-mesh hub --port 8790
```

The hub is a small HTTP server (Python `http.server` + SQLite in `.mesh/hub.db`). It:

- holds the **live mesh**, which starts empty: nobody may ask anybody until you `apply`;
- authenticates every call with a bearer token: one per agent, plus the owner's;
- checks every request against the policy, including `per_hour` limits over the last hour;
- holds encargos in `pending_approval` until an approver decides;
- queues requests per target, and workers long-poll for them;
- records everything in an append-only audit log.

## Tokens

On first start the hub creates the **owner token**; each `apply` creates a token for each new
agent. They are written to `.mesh/tokens.json` (0600) and stored only as SHA-256 hashes in the
database. Hand each agent its own token through `MESH_TOKEN`; the CLI falls back to
`.mesh/tokens.json` when it runs in the hub's folder.

Removing an agent from the mesh revokes its token in the same `apply`: it can no longer call
the hub, and if it comes back later it gets a new token. `owner` and `hub` are reserved names.
The hub's `.mesh/` folder is created 0700 and kept out of git.

## Console

`orquesta-mesh ui` opens the hub's web console at `/ui/`. The CLI asks the hub for a one-time
code with the owner token (`POST /v1/ui/code`, valid 60 s, single use) and opens the browser with
it in the URL fragment, which browsers never send to a server. The page trades it for a console
session (`POST /ui/session`, an `omesh_ui_…` token valid 12 hours) and removes the code from the
address bar. The owner token itself never reaches the browser.

A console session acts as the owner. Sessions live in the hub's memory: restarting the hub signs
everyone out, and *Sign out* ends the session at once.

## Organizations

Organizations group agents for people: a name, a description, a colour and members (an agent
belongs to at most one). The console draws each one as its own region of the graph. They are
owner-only (`GET/POST /v1/orgs`, `POST /v1/orgs/<id>`, `POST /v1/orgs/<id>/delete`) and they
**grant nothing**: who may ask whom is still decided only by `mesh.jsonc`. Deleting an
organization leaves its agents ungrouped.

## Presence

Each worker's calls to the hub mark it online; `GET /v1/presence` (owner) lists when every agent
was last seen. An agent counts as online while it is waiting on the inbox or was seen in the last 45 seconds.

## Workers

```bash
MESH_HUB=https://hub.example.com MESH_TOKEN=… orquesta-mesh serve builder
```

A worker long-polls `GET /v1/inbox`, runs each request with the agent's engine in a fresh
worktree, posts progress notes, and posts the result (or the error). Several workers for the
same agent take turns; a request is claimed by exactly one.

A worker that crashes mid-request does not leave its requester waiting forever: once a running
request has been silent for the agent's `timeout_s` plus two minutes, it fails as `worker_lost`.
If the requester cancels while the agent works, the worker drops the result and keeps serving.

## Request lifecycle

```
            ┌─ denied (no edge, capability, rate limit)
create ─────┼─ pending_approval ──approve──┐
            │        └──deny──► denied     ▼
            └──────────────────────────► queued ──claim──► running ──► completed | failed
                       cancel (requester or owner) from any open state ──► cancelled
```

Every `apply` re-checks the requests still waiting (`queued`, `pending_approval`) against the new
mesh. Those it no longer allows become `denied` with reason `revoked:<why>` before anyone runs them.

## Exposing it

The hub binds to `127.0.0.1` by default. To reach it from other machines, put it behind a TLS
reverse proxy (Caddy, nginx) or a private network (WireGuard, Tailscale). It does not speak TLS
itself.
