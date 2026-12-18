"""Agents, edges and the mesh: the objects a project is made of.

A mesh is deny-by-default: an agent may ask another one only along an edge,
and only for the kind (and capability) the edge grants.

* ``consulta`` - a question. Runs read-only on the target, in a throwaway
  worktree; nothing it does survives.
* ``encargo`` - a work order. Runs on the target in its own worktree and
  branch, and comes back as a context bundle (state + git diff). It is code
  execution on someone else's machine, so it needs approval unless the edge
  explicitly says otherwise.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from . import jsonc

Kind = Literal["consulta", "encargo"]
Approval = Literal["none", "owner", "target"]
Enforce = Literal["on", "shadow", "off"]

ENGINES = ("claude", "codex", "gemini", "kiro", "command")
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,47}$")
RESERVED = ("owner", "hub")


class MeshConfigError(ValueError):
    """A mesh.jsonc or agents/*.jsonc file that cannot be used."""


@dataclass
class Agent:
    """One agent in the mesh: a coding CLI working in its own folder."""

    name: str
    engine: str = "claude"
    workdir: str = "."
    description: str = ""
    offers: list[str] = field(default_factory=list)
    model: str | None = None
    # Only for engine="command": argv run with the prompt on stdin.
    command: list[str] | None = None
    timeout_s: int = 1800

    def __post_init__(self) -> None:
        if not NAME_RE.match(self.name):
            raise MeshConfigError(f"agent name {self.name!r}: use lowercase letters, digits and dashes")
        if self.name in RESERVED:
            raise MeshConfigError(f"agent name {self.name!r} is reserved (the hub's owner, or the hub itself)")
        if self.engine not in ENGINES:
            raise MeshConfigError(f"agent {self.name}: engine must be one of {', '.join(ENGINES)}")
        if self.engine == "command" and not self.command:
            raise MeshConfigError(f"agent {self.name}: engine 'command' needs a command list")


@dataclass
class Edge:
    """Permission for ``frm`` to send ``kind`` requests to ``to``."""

    frm: str
    to: str
    kind: Kind = "consulta"
    capabilities: list[str] = field(default_factory=list)  # empty = any
    approval: Approval | None = None  # default: none for consulta, owner for encargo
    per_hour: int | None = None
    share_diff: bool = True

    def __post_init__(self) -> None:
        if self.kind not in ("consulta", "encargo"):
            raise MeshConfigError(f"edge {self.frm}->{self.to}: kind must be consulta or encargo")
        if self.frm == self.to:
            raise MeshConfigError(f"edge {self.frm}->{self.to}: an agent cannot have an edge to itself")
        if self.approval is None:
            self.approval = "none" if self.kind == "consulta" else "owner"
        if self.approval not in ("none", "owner", "target"):
            raise MeshConfigError(f"edge {self.frm}->{self.to}: approval must be none, owner or target")

    @property
    def key(self) -> str:
        return f"{self.frm}->{self.to}:{self.kind}"


@dataclass
class Mesh:
    """A set of agents and the edges between them."""

    agents: list[Agent]
    edges: list[Edge] = field(default_factory=list)
    name: str = "mesh"
    enforce: Enforce = "on"
    root: Path = field(default_factory=Path.cwd)

    def __post_init__(self) -> None:
        names = [a.name for a in self.agents]
        dup = {n for n in names if names.count(n) > 1}
        if dup:
            raise MeshConfigError(f"duplicate agent names: {', '.join(sorted(dup))}")
        known = set(names)
        for e in self.edges:
            for end in (e.frm, e.to):
                if end not in known:
                    raise MeshConfigError(f"edge {e.key}: unknown agent {end!r}")
        keys = [e.key for e in self.edges]
        dupe = {k for k in keys if keys.count(k) > 1}
        if dupe:
            raise MeshConfigError(f"duplicate edges: {', '.join(sorted(dupe))}")
        if self.enforce not in ("on", "shadow", "off"):
            raise MeshConfigError("enforce must be on, shadow or off")

    def agent(self, name: str) -> Agent:
        for a in self.agents:
            if a.name == name:
                return a
        raise KeyError(name)

    def workdir(self, name: str) -> Path:
        return (self.root / self.agent(name).workdir).resolve()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "enforce": self.enforce,
            "agents": [{k: v for k, v in asdict(a).items() if v not in (None, [], "")} for a in self.agents],
            "edges": [edge_to_dict(e) for e in self.edges],
        }

    def digest(self) -> str:
        """Stable hash of the policy: what plan/apply compare."""
        body = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(body.encode()).hexdigest()[:16]

    def kickoff(self, *, frm: str, to: str, content: str, kind: Kind = "consulta",
                capability: str | None = None, share_diff: bool = False, approve=None, **kw):
        """Run one request in-process, no hub: policy check, approval, then the target's engine."""
        from .local import run_local

        return run_local(self, frm=frm, to=to, content=content, kind=kind,
                         capability=capability, share_diff=share_diff, approve=approve, **kw)


def edge_to_dict(e: Edge) -> dict[str, Any]:
    d: dict[str, Any] = {"from": e.frm, "to": e.to, "kind": e.kind, "approval": e.approval}
    if e.capabilities:
        d["capabilities"] = list(e.capabilities)
    if e.per_hour is not None:
        d["per_hour"] = e.per_hour
    if not e.share_diff:
        d["share_diff"] = False
    return d


EDGE_KEYS = {"from", "to", "kind", "capabilities", "approval", "per_hour", "share_diff"}


def edge_from_dict(d: dict[str, Any]) -> Edge:
    # A misspelled policy key ("perhour", "aproval") would otherwise be dropped
    # silently and the edge would run without that limit.
    extra = set(d) - EDGE_KEYS
    if extra:
        raise MeshConfigError(f"edge {d.get('from')}->{d.get('to')}: unknown keys {', '.join(sorted(extra))}")
    try:
        return Edge(frm=d["from"], to=d["to"], kind=d.get("kind", "consulta"),
                    capabilities=list(d.get("capabilities", [])), approval=d.get("approval"),
                    per_hour=d.get("per_hour"), share_diff=d.get("share_diff", True))
    except KeyError as k:
        raise MeshConfigError(f"edge {d!r}: missing {k}") from None


def agent_from_dict(d: dict[str, Any], name: str | None = None) -> Agent:
    allowed = {"name", "engine", "workdir", "description", "offers", "model", "command", "timeout_s"}
    extra = set(d) - allowed
    if extra:
        raise MeshConfigError(f"agent {name or d.get('name')}: unknown keys {', '.join(sorted(extra))}")
    data = dict(d)
    if name:
        data.setdefault("name", name)
    return Agent(**data)


def load_project(root: str | Path = ".") -> Mesh:
    """Read mesh.jsonc and agents/*.jsonc from a project folder."""
    root = Path(root).resolve()
    cfg_path = root / "mesh.jsonc"
    if not cfg_path.exists():
        raise MeshConfigError(f"no mesh.jsonc in {root} (run `orquesta-mesh create mesh <name>`)")
    cfg = jsonc.load(cfg_path)
    agents: list[Agent] = []
    agents_dir = root / "agents"
    if agents_dir.is_dir():
        for f in sorted(agents_dir.glob("*.jsonc")):
            agents.append(agent_from_dict(jsonc.load(f), name=f.stem))
    for d in cfg.get("agents", []):
        if isinstance(d, dict):
            agents.append(agent_from_dict(d))
    edges = [edge_from_dict(d) for d in cfg.get("edges", [])]
    return Mesh(agents=agents, edges=edges, name=cfg.get("name", root.name),
                enforce=cfg.get("enforce", "on"), root=root)
