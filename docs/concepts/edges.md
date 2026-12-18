# Edges

An **edge** lets one agent send one kind of request to another. With no edge there is no
request: the mesh is **deny by default**.

```jsonc
{ "from": "architect", "to": "builder", "kind": "encargo", "approval": "owner",
  "capabilities": ["implementation"], "per_hour": 10, "share_diff": true }
```

| Attribute | Default | Description |
|---|---|---|
| `from`, `to` | required | Agent names. An agent cannot have an edge to itself. |
| `kind` | `consulta` | `consulta` or `encargo`. Two kinds = two edges. |
| `approval` | `none` for consulta, `owner` for encargo | `none`, `owner` (the hub owner approves) or `target` (the target agent's operator approves). |
| `capabilities` | any | When set, the request must name one of them. |
| `per_hour` | unlimited | Requests per rolling hour on this edge; over it the hub answers 429. |
| `share_diff` | `true` | `false` refuses requests carrying a diff on this edge. |

Any other key is an error, so a misspelled `per_hour` or `approval` fails `check` instead of
leaving the edge without that limit.

## Consulta and encargo

|  | consulta | encargo |
|---|---|---|
| Meaning | A question | A work order |
| Where it runs | Throwaway worktree, CLI in read-only mode | Worktree on branch `mesh/<id>`, CLI may edit |
| What comes back | The answer | The answer **and a diff** of only the new work |
| Afterwards | Worktree and branch deleted | Checkout removed, branch `mesh/<id>` kept with the work committed |
| Approval by default | none | owner |

An encargo is code execution on another agent's machine. Give `approval: "none"` to an encargo
edge only when you would let the requester run that CLI there yourself; `plan` marks it ⚠ risky
and `apply` asks for confirmation.

## Enforce modes

`enforce` in `mesh.jsonc` sets how strict the whole mesh is:

| Mode | Effect |
|---|---|
| `on` | Edges are the only way through. The default. |
| `shadow` | Everything passes, but a request with no matching edge is audited as `request.would_deny` and an encargo still needs the owner. Use it to roll out a mesh on an existing team, then switch to `on`. |
| `off` | No checks. An encargo still needs the owner. |

## The directory

`orquesta-mesh directory --as builder` (or `GET /v1/directory` on the hub) lists every other
agent with its description, its offers and what *you* may send it. Give it to your agents in
their instructions so they know their options.
