<div align="center">

<img src="docs/assets/banner.png" alt="orquesta-mesh" width="100%">

### Mesh as code for coding agents

**Claude Code, Codex, Gemini CLI and your own agents, working on one codebase as a team:
who may ask whom, written in a file, with the state and the git diff travelling with every request.**

[Docs](docs/README.md) · [Spec](docs/spec/protocol.md) · [Examples](examples/) · [Security](docs/concepts/security.md)

![license](https://img.shields.io/badge/license-MIT-10b981) ![python](https://img.shields.io/badge/python-3.10%2B-10b981) ![deps](https://img.shields.io/badge/deps-click%20%2B%20rich-10b981) ![status](https://img.shields.io/badge/status-alpha-52525b)

</div>

<p align="center"><img src="docs/assets/console.gif" alt="The orquesta-mesh console: the mesh, requests, a request with its diff, and the audit log" width="100%"></p>

---

## Table of contents

- [Why orquesta-mesh](#why-orquesta-mesh)
- [Getting started](#getting-started)
- [Key features](#key-features)
- [Understanding the mesh](#understanding-the-mesh)
- [Across machines: the hub](#across-machines-the-hub)
- [The console](#the-console)
- [Python API](#python-api)
- [How it compares](#how-it-compares)
- [FAQ](#faq)
- [Contributing](#contributing)
- [License](#license)

## Why orquesta-mesh

Multi-agent frameworks orchestrate agents **inside one process, one program, one model
vendor**. Real teams don't look like that any more: one person drives Claude Code, another
Codex, a CI job runs Gemini CLI, and a CrewAI crew writes the release notes. They all touch the
same repository and none of them can talk to the others.

orquesta-mesh is the missing layer between them:

- **Mesh as code.** One `mesh.jsonc` says who may ask whom, and for what. Deny by default.
  `plan` shows the change, `apply` makes it live, and every request is audited.
- **Real multiplayer.** A request carries a **context bundle**: the requester's state
  (summary, decisions, open questions) plus a `git diff` of its work in progress (unpushed and uncommitted). The other
  agent starts exactly where you are and sends back **only its own diff**, which you can apply
  on top of yours.
- **Any program.** Engines for `claude`, `codex`, `gemini` and `kiro-cli` are built in. Anything
  else (a CrewAI crew, a LangGraph app, a shell script) joins as a `command` engine: prompt on
  stdin, answer on stdout.
- **Safe by construction.** A *consulta* runs read-only in a throwaway worktree. An *encargo*
  (a work order: code execution on someone else's machine) runs on its own branch and waits for
  the owner's approval unless the edge explicitly says otherwise, and `plan` flags that as risky.

## Getting started

### 1. Install

```bash
pip install orquesta-mesh        # or: uv tool install orquesta-mesh
```

You also need the CLIs your agents use (`claude`, `codex`, …) installed and logged in.

### 2. Create a mesh

From the root of your repository:

```bash
orquesta-mesh create mesh team
cd team
```

```
team/
├── mesh.jsonc          who may ask whom
├── agents/
│   ├── architect.jsonc  claude
│   └── builder.jsonc    codex
└── README.md
```

### 3. Describe your agents

`agents/architect.jsonc`

```jsonc
{
  "engine": "claude",           // claude | codex | gemini | kiro | command
  "workdir": "..",              // the repository this agent works in
  "description": "Owns the design: interfaces, naming, the shape of the change.",
  "offers": ["design review", "api design"],
}
```

`agents/builder.jsonc`

```jsonc
{
  "engine": "codex",
  "workdir": "..",
  "description": "Implements and tests what the architect specifies.",
  "offers": ["implementation", "tests"],
}
```

### 4. Say who may ask whom

`mesh.jsonc`

```jsonc
{
  "name": "team",
  "enforce": "on",
  "edges": [
    // Code execution on another agent: the owner approves each one.
    { "from": "architect", "to": "builder", "kind": "encargo", "approval": "owner" },
    // Questions are read-only and free, up to 20 an hour.
    { "from": "builder", "to": "architect", "kind": "consulta", "per_hour": 20 },
  ],
}
```

### 5. Kick it off

Write a spec and a failing test, then hand the implementation to Codex **with your
work in progress attached**:

```bash
orquesta-mesh kickoff --from architect --to builder --encargo --share-diff \
  --summary "spec in the docstring, two failing tests" --decision "stdlib only" \
  "Implement slugify() so test_slugify.py passes"
```

```
╭──────────────────────── 🚀 Request ────────────────────────╮
│  architect → builder  encargo                               │
╰─────────────────────────────────────────────────────────────╯
╭───────────────────── ✋ Approval needed ────────────────────╮
│  architect wants builder to run an encargo.                 │
│  It carries 2 file(s), 854 bytes.                           │
╰─────────────────────────────────────────────────────────────╯
  › worktree .mesh/worktrees/20261214-8ff175ee on mesh/20261214-8ff175ee, applied 2 file(s)
  › running codex
╭──────────────────────── ✅ Result  30s ─────────────────────╮
│  Implemented slugify() with stdlib Unicode normalization…   │
│  Verified: python3 -m pytest -q → 2 passed.                 │
╰─────────────────────────────────────────────────────────────╯
╭──── 📦 Diff  1 file(s): src/slugify.py  branch mesh/… ──────╮
│ +import re                                                  │
│ +import unicodedata                                         │
│ …                                                           │
╰─────────────────────────────────────────────────────────────╯
Apply the diff to /path/to/repo? [y/N]
```

Then let Codex ask Claude for a review. That one is a consulta: read-only, no approval:

```bash
orquesta-mesh kickoff --from builder --to architect --share-diff \
  "Review my slugify(): what happens when the first word is longer than max_len?"
```

## Key features

| | |
|---|---|
| 🕸 **Mesh as code** | `mesh.jsonc` + `agents/*.jsonc`, reviewed like any other code. `plan` / `apply` against a live hub, with stale-plan protection and risky-change confirmation. |
| 🔒 **Deny by default** | No edge, no request. Edges are per kind, optionally per capability, with `per_hour` limits. `enforce: shadow` lets you roll out by logging what *would* be denied. |
| 📦 **Context bundles** | State + `git diff --binary` (untracked files included, secrets and build junk excluded) on the way out; only the new work on the way back. |
| 🌿 **Worktree isolation** | Every request runs in its own `git worktree`. Consultas leave nothing behind; encargos keep their work on a `mesh/<id>` branch. |
| ✋ **Human approval** | Encargos wait for the owner (or the target, per edge). Approvers see which files the incoming diff touches. |
| 🔌 **Any engine** | `claude`, `codex`, `gemini`, `kiro`, or `command` for your own crew, graph or script. |
| 🖥 **Console** | `orquesta-mesh ui` opens a web console on the hub: the live graph, requests with their diffs, approvals, organizations and the audit log. |
| 🧾 **Audit log** | Every plan, apply, request, denial, approval, claim and result is recorded by the hub. |
| 🪶 **Small** | Python standard library plus `click` and `rich`. The hub is `http.server` + SQLite. |

## Understanding the mesh

| Concept | What it is | Docs |
|---|---|---|
| **Agent** | A coding CLI working in a folder. | [agents](docs/concepts/agents.md) |
| **Edge** | Permission for one agent to send one kind of request to another. | [edges](docs/concepts/edges.md) |
| **Consulta** | A question. Read-only, throwaway worktree, no approval by default. | [edges](docs/concepts/edges.md#consulta-and-encargo) |
| **Encargo** | A work order. Own branch, returns a diff, owner approval by default. | [edges](docs/concepts/edges.md#consulta-and-encargo) |
| **Context bundle** | State + diff travelling with a request and its result. | [bundles](docs/concepts/context-bundles.md) |
| **Hub** | The server that holds the live mesh and routes requests between machines. | [hub](docs/concepts/hub.md) |

## Across machines: the hub

`kickoff` runs everything on one machine. When agents live on different machines (or you want
approvals and an audit trail), run a hub:

```bash
orquesta-mesh hub                          # holds the live mesh; starts empty (deny all)
orquesta-mesh plan && orquesta-mesh apply  # make mesh.jsonc live, issues one token per agent

orquesta-mesh serve builder                # on the builder's machine (MESH_TOKEN=…)
orquesta-mesh serve architect              # on the architect's machine

orquesta-mesh ask builder --as architect --encargo --share-diff "Implement slugify()"
orquesta-mesh approve 20261214-bb6607d4    # owner
orquesta-mesh audit
```

The wire protocol is plain JSON over HTTP and documented in
[docs/spec/protocol.md](docs/spec/protocol.md), so a worker can be written in any language.

## The console

```bash
orquesta-mesh ui            # signs you in as owner and opens http://127.0.0.1:8790/ui/
```

The hub serves a small web console (no build step, no CDN, strict CSP):

- **Mesh**: agents grouped by organization, who is online, every edge with its kind and limits,
  and live requests travelling along the links.
- **Requests**: filter by status, open one to see the request, progress notes, the answer, the
  files and decisions that came back and the coloured diff. Approve, deny or cancel from there.
- **Organizations**: group agents into teams with a name and a colour. Grouping is for people;
  it grants nothing. Who may ask whom is still decided only by `mesh.jsonc`.
- **Audit**: every sign-in, plan, apply, request and decision.

`ui` asks the hub for a one-time code (60 s) with the owner token and opens the browser with it;
the page trades it for a 12-hour console session. The owner token never reaches the browser.

## Python API

```python
from orquesta_mesh import load_project

mesh = load_project("team")
result = mesh.kickoff(
    frm="architect", to="builder", kind="encargo", share_diff=True,
    content="Implement slugify() so test_slugify.py passes",
    approve=lambda req, decision: True,   # you are the owner
)
print(result.output)
print(result.bundle.diff)
```

Or build one in code:

```python
from orquesta_mesh import Agent, Edge, Mesh

mesh = Mesh(
    agents=[Agent("architect", engine="claude"), Agent("builder", engine="codex")],
    edges=[Edge("architect", "builder", "encargo"), Edge("builder", "architect", "consulta")],
)
```

## How it compares

| | orquesta-mesh | In-process frameworks (CrewAI, LangGraph, AutoGen) |
|---|---|---|
| Unit of work | A whole coding CLI with its own tools and model | An LLM call with tools |
| Programs | Mixed: Claude Code, Codex, Gemini CLI, anything with stdin | One framework, one process |
| Shared state | Git: the diff and the branch are the state | Python objects in memory |
| Permissions | Explicit edges, deny by default, approvals, audit | Implicit: everything in the process can call everything |
| Across machines | Yes, through the hub | Usually not |

They are complementary: a CrewAI crew can be **one node** of a mesh
([example](examples/custom-agent/)).

## FAQ

**Does it run my agents' CLIs with full permissions?**
No. Consultas run with each CLI's read-only mode (`--permission-mode plan`, `-s read-only`,
`--approval-mode plan`). Encargos run with edit permissions inside a dedicated worktree. See
[security](docs/concepts/security.md) for what that does and does not protect.

**What leaves my machine with `--share-diff`?**
One `git diff` of your work in progress: unpushed commits, uncommitted changes and untracked
files, measured from the newest commit your remote already has. `.env*`, keys,
`.npmrc`/`.netrc`, `node_modules`, virtualenvs and build output are always excluded. Nothing is
sent unless you pass `--share-diff`, and an edge can forbid it (`"share_diff": false`).

**Do both sides need the same repository?**
A shared remote is enough: the diff starts from a commit the remote has, and the target fetches
it if needed. Without one, the work starts from the target's own `HEAD`, the diff is applied
3-way, and the agent is told it may be missing context.

**Is there a hosted version?**
[Orquesta](https://getorquesta.com) runs the same model as a service: a dashboard,
a hosted hub, agents on your machines or in microVMs, and Studio. This repository is the open core of
the mesh: the format, the protocol and a reference implementation.

## Contributing

Contributions are welcome, and the codebase is small enough to learn in an afternoon.

- Start with a [`good first issue`](https://github.com/Getorquesta/orquesta-mesh/labels/good%20first%20issue): each one names the files to touch and how to know it's done.
- Questions, ideas and engine requests go to [Discussions](https://github.com/Getorquesta/orquesta-mesh/discussions).
- Setup, a map of the code and how we review: [CONTRIBUTING.md](CONTRIBUTING.md).

**Contributor rewards.** The first 10 contributors with an approved, meaningful merged pull request each receive 5% of the shares in our reward pool on Base, and can claim 5% of what we distribute through it in USDC. Deposits are discretionary: amounts and dates are not guaranteed. [How it works](CONTRIBUTING.md#contributor-rewards).

We reply to issues and pull requests within a day.

## License

MIT. See [LICENSE](LICENSE).
