"""Who may ask whom: the one decision every request goes through.

Pure functions, no I/O, so the hub, the in-process runner and the tests all
share exactly the same rules.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .model import KINDS, Edge, Mesh


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str  # ok | unknown_kind | no_edge | capability | rate_limited | unknown_agent | would_deny
    edge: Edge | None = None
    approval: str = "none"
    status: int = 200  # HTTP status the hub answers with when denied

    @property
    def needs_approval(self) -> bool:
        return self.allowed and self.approval != "none"


def find_edge(mesh: Mesh, frm: str, to: str, kind: str) -> Edge | None:
    for e in mesh.edges:
        if e.frm == frm and e.to == to and e.kind == kind:
            return e
    return None


def authorize(mesh: Mesh, frm: str, to: str, kind: str, capability: str | None = None,
              recent: Iterable[float] = (), now: float = 0.0) -> Decision:
    """Decide one request.

    ``recent`` holds the creation times (epoch seconds) of earlier requests on
    the same edge; only the last hour counts toward ``per_hour``.
    """
    if kind not in KINDS:
        return Decision(False, "unknown_kind", status=400)
    names = {a.name for a in mesh.agents}
    if frm not in names or to not in names:
        return Decision(False, "unknown_agent", status=404)
    if frm == to:
        return Decision(False, "no_edge", status=403)

    edge = find_edge(mesh, frm, to, kind)
    verdict = _judge(edge, capability, recent, now)

    if mesh.enforce == "off":
        # Legacy/open mode: everything passes, but an encargo still needs the owner.
        return Decision(True, "ok", edge, edge.approval if edge else ("owner" if kind == "encargo" else "none"))
    if mesh.enforce == "shadow" and not verdict.allowed:
        # Let it through, record what "on" would have done.
        return Decision(True, "would_deny", edge, "owner" if kind == "encargo" else "none")
    return verdict


def _judge(edge: Edge | None, capability: str | None, recent: Iterable[float], now: float) -> Decision:
    if edge is None:
        return Decision(False, "no_edge", status=403)
    if edge.capabilities and capability not in edge.capabilities:
        return Decision(False, "capability", edge, status=403)
    if edge.per_hour is not None:
        last_hour = [t for t in recent if now - t < 3600]
        if len(last_hour) >= edge.per_hour:
            return Decision(False, "rate_limited", edge, status=429)
    return Decision(True, "ok", edge, edge.approval or "none")


def directory(mesh: Mesh, frm: str) -> list[dict]:
    """What ``frm`` may ask, per target: shown to agents so they know their options."""
    out = []
    for a in mesh.agents:
        if a.name == frm:
            continue
        routes = [{"kind": e.kind, "capabilities": e.capabilities, "approval": e.approval}
                  for e in mesh.edges if e.frm == frm and e.to == a.name]
        out.append({"name": a.name, "engine": a.engine, "description": a.description,
                    "offers": a.offers, "allowed": routes})
    return out
