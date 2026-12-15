"""Running one request on its target agent: the part the hub worker and
``Mesh.kickoff`` share.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import context, engines
from .context import Bundle
from .model import Agent

ProgressFn = Callable[[str], None]


@dataclass
class Request:
    id: str
    frm: str
    to: str
    kind: str
    content: str
    capability: str | None = None
    bundle: Bundle = field(default_factory=Bundle)


@dataclass
class Result:
    request_id: str
    output: str
    bundle: Bundle
    branch: str | None = None
    applied: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"request_id": self.request_id, "output": self.output, "bundle": self.bundle.to_dict(),
                "branch": self.branch}


def build_prompt(req: Request, agent: Agent, incoming_applied: bool, missing_base: str | None = None) -> str:
    b = req.bundle
    lines = [
        f"You are `{agent.name}`, one agent in an agent mesh. `{req.frm}` sent you a "
        f"{'question (consulta)' if req.kind == 'consulta' else 'work order (encargo)'}.",
        "",
    ]
    if req.kind == "consulta":
        lines += ["Answer it. This is read-only: read and run read-only commands, change nothing.", ""]
    else:
        lines += ["Do the work in this folder: it is a git worktree on its own branch made for this request.",
                  "Leave the changes in the working tree; do not commit, push or switch branches.",
                  "End with a short summary of what you changed and why.", ""]
    if req.capability:
        lines += [f"Capability requested: {req.capability}", ""]
    lines += ["## Request", req.content.strip(), ""]
    st = b.state
    if not st.empty():
        lines += [f"## State from {req.frm}"]
        if st.summary:
            lines += [st.summary.strip()]
        if st.decisions:
            lines += ["Decisions already taken (keep them):"] + [f"- {d}" for d in st.decisions]
        if st.open_questions:
            lines += ["Open questions:"] + [f"- {q}" for q in st.open_questions]
        if st.files:
            lines += ["Files they touched: " + ", ".join(st.files[:40])]
        lines += [""]
    if b.diff.strip():
        if incoming_applied:
            lines += [f"## Their work in progress ({b.stat()})",
                      f"Already applied in this folder on top of {str(b.base)[:12]}. Build on them.", ""]
        else:
            lines += [f"## Their work in progress ({b.stat()})", "```diff", b.diff[:60_000], "```", ""]
    if missing_base:
        lines += ["## Warning: different starting point",
                  f"`{req.frm}` works from commit {missing_base[:12]}, which this repository does not have "
                  "(not pushed, or a different repository). This folder is at your own latest commit"
                  + (" with their changes applied on top" if incoming_applied else "") + ". "
                  "If something they mention is not here, say so plainly instead of guessing.", ""]
    return "\n".join(lines)


def execute(agent: Agent, workdir: Path, req: Request, *, keep_branch: bool = True,
            progress: ProgressFn | None = None) -> Result:
    """Run ``req`` on ``agent`` inside a fresh worktree of ``workdir`` and collect its result bundle."""
    say = progress or (lambda _m: None)
    if not context.is_repo(workdir):
        if req.kind == "encargo":
            raise context.ContextError(f"{agent.name}: an encargo needs a git repository at {workdir}")
        if agent.engine == "command":
            # A command agent has no read-only mode: the throwaway worktree is its only fence,
            # so without one a consulta would run in the real folder.
            raise context.ContextError(f"{agent.name}: a command agent needs a git repository at {workdir}")
        say("no git repository: answering in place, read-only")
        r = engines.run(agent, build_prompt(req, agent, incoming_applied=False), workdir, req.kind)
        return Result(req.id, r.output, Bundle(origin=agent.name))

    ws = context.open_workspace(workdir, req.id, req.bundle)
    applied = bool(req.bundle.diff.strip())
    say(f"worktree {ws.path.relative_to(ws.repo)} on {ws.branch}" + (f", applied {req.bundle.stat()}" if applied else ""))
    try:
        say(f"running {agent.engine}")
        if ws.missing_base:
            say(f"warning: base {ws.missing_base[:12]} is not in this repository; working from {ws.start[:12]}")
        r = engines.run(agent, build_prompt(req, agent, incoming_applied=applied, missing_base=ws.missing_base),
                        ws.path, req.kind,
                        extra_env={"MESH_REQUEST_ID": req.id, "MESH_FROM": req.frm})
        if req.kind == "consulta":
            return Result(req.id, r.output, Bundle(origin=agent.name))
        out = ws.result(origin=agent.name)
        out.state.summary = r.output[-4000:]
        say(f"result: {out.stat()}")
        if keep_branch and out.diff.strip():
            context.commit_all(ws.path, f"mesh: {req.id} by {agent.name}")
        return Result(req.id, r.output, out, branch=ws.branch if keep_branch else None)
    finally:
        if req.kind == "consulta" or not keep_branch:
            ws.remove()
        else:
            # Keep the branch (it holds the work), drop the checkout.
            context.git(ws.repo, "worktree", "remove", "--force", str(ws.path), check=False)
