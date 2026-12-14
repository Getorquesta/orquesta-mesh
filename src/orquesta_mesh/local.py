"""In-process mode: run one request on this machine with no hub.

Same policy and the same runtime as the hub; approval is asked through a
callback (the CLI prompts on the terminal).
"""
from __future__ import annotations

import time
import uuid
from typing import TYPE_CHECKING, Callable

from . import context, policy
from .context import Bundle
from .runtime import Request, Result, execute

if TYPE_CHECKING:
    from .model import Mesh


class MeshDenied(PermissionError):
    def __init__(self, reason: str, status: int = 403):
        super().__init__(reason)
        self.reason = reason
        self.status = status


def new_request_id() -> str:
    return time.strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:8]


def run_local(mesh: "Mesh", *, frm: str, to: str, content: str, kind: str = "consulta",
              capability: str | None = None, share_diff: bool = False,
              approve: Callable[[Request, policy.Decision], bool] | None = None,
              progress: Callable[[str], None] | None = None, keep_branch: bool = True,
              state: context.State | None = None) -> Result:
    decision = policy.authorize(mesh, frm, to, kind, capability)
    if not decision.allowed:
        raise MeshDenied(decision.reason, decision.status)

    bundle = Bundle(state=state or context.State(), origin=frm)
    edge_allows_diff = decision.edge.share_diff if decision.edge else True
    if share_diff:
        if not edge_allows_diff:
            raise MeshDenied("share_diff_disabled")
        src, dst = mesh.workdir(frm), mesh.workdir(to)
        # Same machine: if the target already has our HEAD, only uncommitted work needs to travel.
        h = context.head(src)
        base = h if h and context.is_repo(dst) and context.has_commit(dst, h) else None
        bundle = context.capture(src, state=state, origin=frm, base=base)

    req = Request(id=new_request_id(), frm=frm, to=to, kind=kind, content=content,
                  capability=capability, bundle=bundle)
    if decision.needs_approval:
        if approve is None or not approve(req, decision):
            raise MeshDenied("not_approved")
    return execute(mesh.agent(to), mesh.workdir(to), req, keep_branch=keep_branch, progress=progress)
