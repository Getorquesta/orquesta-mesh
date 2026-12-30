# Security

An agent mesh lets programs ask other programs to run code. orquesta-mesh is built to make that
explicit and bounded, not to make it safe in every setup. Read this before you give an edge to
anything you don't fully trust.

## What is enforced

- **Deny by default.** No edge, no request; the hub's live mesh starts empty.
- **Identity.** Every hub call carries a bearer token bound to one agent (or the owner). The
  sender of a request is taken from the token, never from the body.
- **Encargos need approval** by default, from the owner or the target, never the requester.
- **Mesh changes are owner-only**, go through `plan`/`apply`, and risky ones need confirmation.
- **Scoped reads.** An agent can read only requests it sent or received, its own directory, and
  the mesh without the other agents' working directories and commands.
- **Revocation is immediate.** Removing an agent or an edge revokes the agent's token and stops
  every waiting request the new mesh no longer allows; nothing approved earlier sneaks through.
- **Malformed input is refused whole.** A bad body gets a 400 and the database is rolled back:
  no half-written request, and no crashed worker.
- **Secrets stay home.** Bundles never include `.env*`, keys, `.npmrc`/`.netrc`; tokens are
  stored hashed; prompts go on stdin, not argv.
- **Audit.** Every decision is logged by the hub.
- **Console sign-in without the owner token.** The browser gets a one-time code (60 s, in the
  URL fragment) and trades it for a 12-hour session kept only in the hub's memory. The console is
  served with a strict Content Security Policy (`default-src 'none'`, only same-origin script and style, nothing inline,
  `frame-ancestors 'none'`). A console session has owner rights: treat the browser it runs in
  accordingly, and sign out on shared machines.

## What is *not* a sandbox

- The **worktree** keeps a request away from your checkout and your branch. It does not stop a
  CLI with edit or shell permissions from reading or writing elsewhere on the machine.
- The **read-only modes** of consultas are the CLIs' own (`plan`, `read-only`). They are as strong
  as each CLI makes them. A `command` agent has no read-only mode at all: its consultas are
  fenced only by the throwaway worktree, so it refuses every request when its workdir is not a
  git repository. Other engines answer a consulta in place there, with their read-only mode.
- **Prompt injection** travels: content, state and diffs are written by another agent. Treat a
  request like a pull request from a colleague: an encargo edge with `approval: "none"` is
  roughly "this agent may run code here".

For untrusted peers, run the worker in a container or VM with only the repository mounted, and
keep encargo edges on approval.

## Operational advice

- Keep the hub on localhost or a private network; use TLS for anything else.
- One token per agent and machine; rotate with `orquesta-mesh rotate-token <agent>` in the hub's folder (the old token stops working at once).
- Start new meshes with `enforce: "shadow"`, read the audit, then switch to `on`.

## Reporting a vulnerability

Please email security@getorquesta.com rather than opening a public issue.
