"""Talking to a hub: the requester side (ask, wait, apply) and the worker side
(claim, run, report). Standard library only.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import context, runtime
from .context import Bundle
from .model import Agent


class HubError(RuntimeError):
    def __init__(self, status: int, body: dict):
        super().__init__(f"{status} {body.get('error', '')} {body.get('message', '')}".strip())
        self.status = status
        self.body = body


class Client:
    def __init__(self, url: str, token: str, timeout: float = 60.0):
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def call(self, method: str, path: str, body: dict | None = None, timeout: float | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self.token}",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {"error": raw.decode(errors="replace")[:200]}
            raise HubError(e.code, payload) from None

    # -- requester --------------------------------------------------------
    def ask(self, to: str, content: str, kind: str = "consulta", capability: str | None = None,
            bundle: Bundle | None = None) -> dict:
        body: dict[str, Any] = {"to": to, "content": content, "kind": kind}
        if capability:
            body["capability"] = capability
        if bundle is not None:
            body["bundle"] = bundle.to_dict()
        return self.call("POST", "/v1/requests", body)[1]

    def get(self, rid: str) -> dict:
        return self.call("GET", f"/v1/requests/{rid}")[1]

    def wait(self, rid: str, timeout: float = 3600, poll: float = 2.0,
             on_change: Callable[[dict], None] | None = None) -> dict:
        end = time.time() + timeout
        seen = None
        while True:
            r = self.get(rid)
            marker = (r["status"], len(r.get("progress") or []))
            if marker != seen and on_change:
                on_change(r)
            seen = marker
            if r["status"] in ("completed", "failed", "denied", "cancelled"):
                return r
            if time.time() > end:
                raise TimeoutError(f"request {rid} still {r['status']} after {timeout:.0f}s")
            time.sleep(poll)

    # -- worker -----------------------------------------------------------
    def claim(self, wait: float = 20) -> dict | None:
        status, body = self.call("GET", f"/v1/inbox?wait={wait}", timeout=wait + 15)
        return body if status == 200 else None

    def progress(self, rid: str, note: str) -> None:
        try:
            self.call("POST", f"/v1/requests/{rid}/progress", {"note": note})
        except (HubError, OSError):  # progress is best effort
            pass

    def finish(self, rid: str, result: dict | None = None, error: str | None = None) -> dict:
        return self.call("POST", f"/v1/requests/{rid}/result", {"result": result} if error is None else {"error": error})[1]


def apply_result(workdir: str | Path, result: dict) -> list[str]:
    """Apply a completed encargo's diff onto the requester's working tree."""
    bundle = Bundle.from_dict((result or {}).get("bundle"))
    return context.apply(workdir, bundle.diff)


def work_once(client: Client, agent: Agent, workdir: Path, wait: float = 20,
              log: Callable[[str], None] = lambda _m: None) -> str | None:
    """Claim one request (long-poll), run it, report. Returns the request id or None."""
    job = client.claim(wait)
    if not job:
        return None
    rid = job["id"]
    log(f"{rid} from {job['from']} ({job['kind']}): {job['content'][:80]}")
    req = runtime.Request(id=rid, frm=job["from"], to=agent.name, kind=job["kind"], content=job["content"],
                          capability=job.get("capability"), bundle=Bundle.from_dict(job.get("bundle")))

    def note(msg: str) -> None:
        log(f"{rid} {msg}")
        client.progress(rid, msg)

    try:
        res = runtime.execute(agent, workdir, req, progress=note)
    except Exception as e:  # report every failure; the requester is waiting on it
        _report(client, rid, log, error=str(e))
        log(f"{rid} failed: {e}")
        return rid
    if _report(client, rid, log, result=res.to_dict()):
        log(f"{rid} done: {res.bundle.stat()}")
    return rid


def _report(client: Client, rid: str, log: Callable[[str], None], **kw: Any) -> bool:
    """Send the result. A request cancelled (or revoked) meanwhile is not the worker's problem."""
    try:
        client.finish(rid, **kw)
        return True
    except HubError as e:
        if e.status in (401, 403):
            raise
        log(f"{rid} result not taken ({e}); it was cancelled or closed meanwhile")
        return False
