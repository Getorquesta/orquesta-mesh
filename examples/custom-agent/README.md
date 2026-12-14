# Bring your own agent

The `command` engine runs any program: the prompt arrives on **stdin**, the answer goes to
**stdout**, and files it changes in its working directory become the result diff of an encargo.

```jsonc
// agents/notes.jsonc
{
  "engine": "command",
  "command": ["python3", "agents/release_notes.py"],
  "workdir": "..",
  "description": "Writes release notes from the diff it is given.",
}
```

Environment it gets: `MESH_AGENT`, `MESH_KIND` (`consulta`|`encargo`), `MESH_FROM`,
`MESH_REQUEST_ID`. Exit non-zero to fail the request.

- [`release_notes.py`](agents/release_notes.py): no framework, no model; reads the incoming diff from git and
  writes `CHANGES.md`. A good first test of a mesh.
- [`crew_agent.py`](agents/crew_agent.py): a CrewAI crew as one node of the mesh, so Claude Code
  or Codex can send it work and it can be sent work back.

The requester's diff is **not** pasted into the prompt: it is already applied in the working
directory and committed as `mesh: context from <requester>`, so `git diff HEAD~1 HEAD` shows it
and anything you change afterwards is your result.
