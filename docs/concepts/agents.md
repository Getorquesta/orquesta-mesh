# Agents

An **agent** is a coding CLI working in a folder. It is described by one file,
`agents/<name>.jsonc`; the file name is the agent's name.

```jsonc
{
  "engine": "codex",
  "workdir": "..",
  "description": "Implements and tests what the architect specifies.",
  "offers": ["implementation", "tests"],
  "model": "gpt-5.6-terra",
  "timeout_s": 1800,
}
```

| Attribute | Required | Description |
|---|---|---|
| `engine` | no (`claude`) | Which program runs the requests this agent receives. |
| `workdir` | no (`.`) | Its folder, relative to the mesh folder. Must be a git repository for encargos and diffs. |
| `description` | no | One line, shown to the other agents in the directory. |
| `offers` | no | What it is good for. Shown in the directory; not enforced. |
| `model` | no | Passed to the CLI's model flag. Omit to use the CLI's own default. |
| `command` | for `command` | argv for the `command` engine. |
| `timeout_s` | no (`1800`) | A run longer than this fails. |

Names are lowercase letters, digits and dashes.

## Engines

Each engine runs the CLI headless with the prompt on **stdin** (no argv length limits, and the
prompt never shows in `ps`). Read-only vs. may-edit is mapped to each CLI's own flags:

| Engine | consulta (read-only) | encargo (may edit) |
|---|---|---|
| `claude` | `claude -p --permission-mode plan` | `claude -p --permission-mode acceptEdits` |
| `codex` | `codex exec -s read-only` | `codex exec -s workspace-write` |
| `gemini` | `gemini --approval-mode plan` | `gemini --approval-mode auto_edit` |
| `kiro` | `kiro-cli chat --no-interactive --trust-tools=fs_read` | `kiro-cli chat --no-interactive --trust-all-tools` |
| `command` | your argv | your argv |

## The `command` engine: bring your own agent

Anything that reads a prompt on stdin and prints an answer can be an agent: a CrewAI crew, a
LangGraph app, a script around an HTTP API. It runs in the request's worktree with:

| Variable | Value |
|---|---|
| `MESH_AGENT` | this agent's name |
| `MESH_KIND` | `consulta` or `encargo` |
| `MESH_FROM` | the requesting agent |
| `MESH_REQUEST_ID` | the request id |

Files it changes in the working directory become the result diff. Exit non-zero to fail
the request; the end of stderr is reported. See [examples/custom-agent](../../examples/custom-agent/).
