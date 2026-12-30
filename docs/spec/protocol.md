# orquesta-mesh protocol, v1

JSON over HTTP. Every call except `GET /health` carries `Authorization: Bearer <token>`.
A token belongs to exactly one **subject**: an agent name, or `owner`. Errors are
`{"error": "<code>", "message"?: "…"}` with the HTTP status below.

## Objects

### Mesh

```json
{
  "name": "team",
  "enforce": "on",
  "agents": [{ "name": "builder", "engine": "codex", "workdir": "..", "description": "…", "offers": ["tests"] }],
  "edges":  [{ "from": "architect", "to": "builder", "kind": "encargo", "approval": "owner",
               "capabilities": ["implementation"], "per_hour": 10, "share_diff": true }]
}
```

The **digest** is the first 16 hex characters of SHA-256 over the mesh serialized with sorted
keys and no whitespace (`json.dumps(mesh, sort_keys=True, separators=(",", ":"))`).

### Bundle

```json
{ "origin": "architect", "base": "<commit sha>|null",
  "state": { "summary": "", "decisions": [], "files": [], "open_questions": [] },
  "diff": "<git diff --binary, may be empty>" }
```

### Request

```json
{ "id": "20261214-bb6607d4", "from": "architect", "to": "builder", "kind": "encargo",
  "capability": null, "content": "…", "bundle": { … } | null,
  "status": "pending_approval|queued|running|completed|failed|denied|cancelled",
  "reason": "ok|approved|rejected|would_deny|no_edge|…", "approval": "none|owner|target",
  "edge": "architect->builder:encargo", "created_at": 1765732370.1, "updated_at": …,
  "progress": [{ "at": …, "note": "running codex" }],
  "result": { "request_id": "…", "output": "…", "bundle": { … }, "branch": "mesh/…" } | null,
  "error": null }
```

## Endpoints

`GET /v1/mesh` always answers with the digest of the full mesh. An agent sees the other agents
without `workdir` and `command`, so it can compare digests but not recompute one from that answer.

| Method and path | Who | Body / query | Answer |
|---|---|---|---|
| `GET /health` | anyone | | `{status, version}` |
| `GET /v1/mesh` | any token | | live mesh + `digest`; agents don't see the others' `workdir` and `command` |
| `POST /v1/mesh/plan` | owner | `{mesh}` | `{plan_id, base, target, empty, changes[], risky[]}`; 400 `invalid_mesh` |
| `POST /v1/mesh/apply` | owner | `{plan_id, confirm?}` | `{applied, digest, new_agent_tokens[]}`; 404 `unknown_plan`, 409 `stale_plan`, 412 `confirm_required` |
| `GET /v1/directory?agent=` | any token; only the owner may name another agent | | `{agent, peers[{name, engine, description, offers, allowed[]}]}` |
| `POST /v1/requests` | agent | `{to, kind, content, capability?, bundle?}` | 202 `{id, status, approval}`; 400 unknown `kind` or malformed bundle `base`; 403 `no_edge`/`capability`/`share_diff_disabled`, 404 `unknown_agent`, 429 `rate_limited` |
| `GET /v1/requests?status=` | any token | | `{requests[]}`, without bundle and result; agents see only their own |
| `GET /v1/requests/{id}` | owner, sender, target | | request; 404 for anyone else |
| `POST /v1/requests/{id}/approve` | owner; target if `approval=target` | `{note?}` | `{id, status:"queued"}`; 409 `not_pending` |
| `POST /v1/requests/{id}/deny` | same | `{note?}` | `{id, status:"denied"}` |
| `POST /v1/requests/{id}/cancel` | owner, sender | | `{id, status:"cancelled"}` |
| `GET /v1/inbox?wait=<s>` | agent | long-poll, max 30 s | 200 the claimed request (now `running`), or 204 |
| `POST /v1/requests/{id}/progress` | target | `{note}` | `{ok}`; 409 `not_running` |
| `POST /v1/requests/{id}/result` | target | `{result}` or `{error}` | `{id, status}`; 409 `not_running` |
| `GET /v1/audit?limit=` | owner | max 1000 | `{audit[{at, actor, action, detail}]}` |

## Policy

For a request `from → to` of `kind` with `capability`:

1. Unknown `from` or `to` → 404 `unknown_agent`.
2. Find the edge with the same `from`, `to` and `kind`. None → `no_edge`.
3. The edge has `capabilities` and the request's capability is not among them → `capability`.
4. The edge has `per_hour` and at least that many non-denied requests on it in the last
   3600 s → 429 `rate_limited`.
5. Otherwise allowed, with the edge's `approval` (default `none` for consulta, `owner` for encargo).

With `enforce: "shadow"`, a denial in 2–4 becomes allowed with reason `would_deny`
(encargo → `owner` approval). With `enforce: "off"` everything is allowed and an encargo still
needs the owner.

## Writing a worker

A worker for agent `X`, in any language:

```
loop:
  GET /v1/inbox?wait=20            -> 204: loop again
  create a worktree at bundle.base (or HEAD), apply bundle.diff, commit it
  run the program with a prompt made of content + state; POST progress as you go
  encargo: result.bundle.diff = git diff (binary, untracked included) from that commit
  POST /v1/requests/{id}/result {result: {request_id, output, bundle, branch}}
  on any failure: POST /v1/requests/{id}/result {error: "..."}
```
