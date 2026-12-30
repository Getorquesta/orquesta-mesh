"""The hub: a small HTTP server that holds the live mesh, routes requests
between agents on different machines, asks the owner to approve, and keeps an
audit log. Standard library only (http.server + sqlite3).

The live mesh starts empty (nobody may ask anybody) and only changes through
``plan`` + ``apply``. Every request goes through :func:`policy.authorize`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __version__, policy
from .context import SHA_RE
from .local import new_request_id
from .model import KINDS, Mesh, agent_from_dict, edge_from_dict, MeshConfigError
from .plan import diff as plan_diff

OPEN = ("queued", "pending_approval", "running")
MAX_BODY = 4_000_000
MAX_AUDIT = 1000  # rows per page of the audit log
MAX_NOTE = 500
# A running request whose worker has been silent this long past the agent's own
# timeout is lost (the worker crashed or was killed): it fails instead of
# leaving its requester waiting forever.
LOST_GRACE_S = 120
# The web console signs in with a single-use code (``orquesta-mesh ui``) and
# gets a session that lives only in the hub's memory.
UI_CODE_TTL_S = 60
UI_SESSION_TTL_S = 12 * 3600
# An agent whose worker pulled the inbox this recently is shown as online.
ONLINE_S = 45
UI_DIR = Path(__file__).parent / "ui"
UI_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml"}
UI_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
          "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class BadRequest(ValueError):
    pass


def _check_bundle(b: Any) -> None:
    if b is None:
        return
    if not isinstance(b, dict):
        raise BadRequest("bundle must be an object")
    st = b.get("state")
    if st is not None and not isinstance(st, dict):
        raise BadRequest("bundle.state must be an object")
    for k in ("summary",):
        if st and not isinstance(st.get(k, ""), str):
            raise BadRequest(f"bundle.state.{k} must be a string")
    for k in ("decisions", "files", "open_questions"):
        if st and not isinstance(st.get(k, []), list):
            raise BadRequest(f"bundle.state.{k} must be a list")
    for k in ("diff", "origin"):
        if not isinstance(b.get(k) or "", str):
            raise BadRequest(f"bundle.{k} must be a string")
    if b.get("base") is not None and not isinstance(b["base"], str):
        raise BadRequest("bundle.base must be a string")
    if b.get("base") and not SHA_RE.match(b["base"]):
        raise BadRequest("bundle.base must be a commit sha")


ORG_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,47}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
ORG_COLORS = ("#22c55e", "#3b82f6", "#a78bfa", "#f59e0b", "#ec4899", "#14b8a6", "#ef4444", "#eab308")


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return (s if s[:1].isalpha() else f"org-{s}")[:48].rstrip("-") or "org"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tokens (hash TEXT PRIMARY KEY, subject TEXT NOT NULL, created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS plans (id TEXT PRIMARY KEY, base TEXT, target TEXT, body TEXT, created_at REAL);
                CREATE TABLE IF NOT EXISTS requests (
                  id TEXT PRIMARY KEY, frm TEXT, to_agent TEXT, kind TEXT, capability TEXT, content TEXT,
                  bundle TEXT, status TEXT, reason TEXT, approval TEXT, edge TEXT,
                  created_at REAL, updated_at REAL, result TEXT, error TEXT, progress TEXT DEFAULT '[]');
                CREATE INDEX IF NOT EXISTS requests_to ON requests (to_agent, status, created_at);
                CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, actor TEXT, action TEXT, detail TEXT);
                CREATE TABLE IF NOT EXISTS orgs (id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
                  color TEXT NOT NULL, created_at REAL, updated_at REAL);
                CREATE TABLE IF NOT EXISTS org_members (agent TEXT PRIMARY KEY, org TEXT NOT NULL REFERENCES orgs(id));
                """
            )
            self.db.commit()

    # -- mesh -------------------------------------------------------------
    def live(self) -> dict[str, Any]:
        row = self.db.execute("SELECT value FROM meta WHERE key='mesh'").fetchone()
        return json.loads(row["value"]) if row else {"name": "mesh", "enforce": "on", "agents": [], "edges": []}

    def live_mesh(self) -> Mesh:
        d = self.live()
        return Mesh(agents=[agent_from_dict(a) for a in d.get("agents", [])],
                    edges=[edge_from_dict(e) for e in d.get("edges", [])],
                    name=d.get("name", "mesh"), enforce=d.get("enforce", "on"))

    def set_live(self, d: dict[str, Any]) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('mesh', ?)", (json.dumps(d),))

    # -- tokens -----------------------------------------------------------
    def issue(self, subject: str) -> str:
        token = f"omesh_{subject}_{secrets.token_urlsafe(24)}"
        with self.lock:
            self.db.execute("DELETE FROM tokens WHERE subject=?", (subject,))
            self.db.execute("INSERT INTO tokens VALUES (?, ?, ?)", (_hash(token), subject, time.time()))
            self.db.commit()
        return token

    def subject(self, token: str | None) -> str | None:
        if not token:
            return None
        with self.lock:  # called before the request takes the lock: one connection, many threads
            row = self.db.execute("SELECT subject FROM tokens WHERE hash=?", (_hash(token),)).fetchone()
        return row["subject"] if row else None

    def revoke(self, subject: str) -> None:
        self.db.execute("DELETE FROM tokens WHERE subject=?", (subject,))

    def has_subject(self, subject: str) -> bool:
        return self.db.execute("SELECT 1 FROM tokens WHERE subject=?", (subject,)).fetchone() is not None

    # -- audit ------------------------------------------------------------
    def audit(self, actor: str, action: str, **detail: Any) -> None:
        self.db.execute("INSERT INTO audit (at, actor, action, detail) VALUES (?, ?, ?, ?)",
                        (time.time(), actor, action, json.dumps(detail)))

    def audit_log(self, limit: int = 100) -> list[dict]:
        limit = max(1, min(limit, MAX_AUDIT))
        rows = self.db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"at": r["at"], "actor": r["actor"], "action": r["action"], "detail": json.loads(r["detail"])}
                for r in rows]

    # -- requests ---------------------------------------------------------
    def recent_on_edge(self, frm: str, to: str, kind: str) -> list[float]:
        rows = self.db.execute(
            "SELECT created_at FROM requests WHERE frm=? AND to_agent=? AND kind=? AND created_at > ? AND status != 'denied'",
            (frm, to, kind, time.time() - 3600)).fetchall()
        return [r["created_at"] for r in rows]

    def request(self, rid: str) -> dict | None:
        r = self.db.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone()
        return _row(r) if r else None

    def update(self, rid: str, **fields: Any) -> None:
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE requests SET {cols} WHERE id=?", (*fields.values(), rid))


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in ("bundle", "result", "progress"):
        if d.get(k):
            d[k] = json.loads(d[k])
    d["from"] = d.pop("frm")
    d["to"] = d.pop("to_agent")
    return d


class Hub:
    """Everything the HTTP layer calls; kept separate so tests drive it directly."""

    def __init__(self, store: Store, tokens_file: Path | None = None):
        self.store = store
        self.tokens_file = tokens_file
        self.cond = threading.Condition(store.lock)
        self.seen: dict[str, float] = {}      # agent -> last inbox pull
        self.waiting: dict[str, int] = {}     # agent -> inbox pulls in progress
        self.ui_codes: dict[str, float] = {}  # sha256(code) -> expiry
        self.ui_sessions: dict[str, float] = {}  # sha256(token) -> expiry

    # -- web console sign-in ----------------------------------------------
    def ui_code(self, who: str) -> tuple[int, dict]:
        if who != "owner":
            return 403, {"error": "owner_only"}
        code = secrets.token_urlsafe(24)
        now = time.time()
        with self.store.lock:
            self.ui_codes = {h: t for h, t in self.ui_codes.items() if t > now}
            self.ui_codes[_hash(code)] = now + UI_CODE_TTL_S
            self.store.audit(who, "ui.code")
            self.store.db.commit()
        return 200, {"code": code, "expires_in": UI_CODE_TTL_S}

    def ui_exchange(self, code: Any) -> tuple[int, dict]:
        if not isinstance(code, str) or not code:
            return 400, {"error": "code_required"}
        with self.store.lock:
            exp = self.ui_codes.pop(_hash(code), 0)  # single use, whatever happens next
            if exp < time.time():
                return 401, {"error": "bad_or_expired_code"}
            token = f"omesh_ui_{secrets.token_urlsafe(32)}"
            self.ui_sessions[_hash(token)] = time.time() + UI_SESSION_TTL_S
            self.store.audit("owner", "ui.signin")
            self.store.db.commit()
        return 200, {"token": token, "expires_in": UI_SESSION_TTL_S}

    def ui_signout(self, token: str) -> tuple[int, dict]:
        self.ui_sessions.pop(_hash(token), None)
        return 200, {"ok": True}

    def who(self, token: str | None) -> str | None:
        if not token:
            return None
        if token.startswith("omesh_ui_"):
            exp = self.ui_sessions.get(_hash(token), 0)
            return "owner" if exp > time.time() else None
        return self.store.subject(token)

    def presence(self) -> tuple[int, dict]:
        now = time.time()
        agents = {}
        for a in self.store.live_mesh().agents:
            last = self.seen.get(a.name)
            online = self.waiting.get(a.name, 0) > 0 or (last is not None and now - last < ONLINE_S)
            agents[a.name] = {"online": online, "last_seen": last}
        return 200, {"agents": agents, "now": now}

    # Every method returns (status, body).
    def export(self, who: str) -> tuple[int, dict]:
        live = self.store.live_mesh()
        mesh = live.to_dict()
        if who != "owner":
            # Where and how the others run is between them and the owner. The digest
            # below stays the live one, so agents can still tell when the mesh changes.
            for a in mesh["agents"]:
                if a["name"] != who:
                    a.pop("workdir", None)
                    a.pop("command", None)
        return 200, {**mesh, "digest": live.digest()}

    def plan(self, actor: str, wanted: dict) -> tuple[int, dict]:
        try:
            target = Mesh(agents=[agent_from_dict(a) for a in wanted.get("agents", [])],
                          edges=[edge_from_dict(e) for e in wanted.get("edges", [])],
                          name=wanted.get("name", "mesh"), enforce=wanted.get("enforce", "on"))
        except (MeshConfigError, TypeError) as e:
            return 400, {"error": "invalid_mesh", "message": str(e)}
        live = self.store.live_mesh()
        p = plan_diff(live.to_dict(), target.to_dict(), live.digest(), target.digest())
        with self.store.lock:
            self.store.db.execute("INSERT OR REPLACE INTO plans VALUES (?, ?, ?, ?, ?)",
                                  (p.id, p.base, p.target, json.dumps(target.to_dict()), time.time()))
            self.store.audit(actor, "mesh.plan", plan_id=p.id, changes=len(p.changes))
            self.store.db.commit()
        return 200, {"plan_id": p.id, "base": p.base, "target": p.target, "empty": p.empty,
                     "changes": [c.line() for c in p.changes], "risky": [c.line() for c in p.risky]}

    def apply(self, actor: str, plan_id: str, confirm_risky: bool) -> tuple[int, dict]:
        with self.store.lock:
            row = self.store.db.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
            if not row:
                return 404, {"error": "unknown_plan"}
            live = self.store.live_mesh()
            if live.digest() != row["base"]:
                return 409, {"error": "stale_plan", "message": "the live mesh changed since this plan; plan again"}
            target = json.loads(row["body"])
            p = plan_diff(live.to_dict(), target, row["base"], row["target"])
            if p.risky and not confirm_risky:
                return 412, {"error": "confirm_required", "risky": [c.line() for c in p.risky]}
            self.store.set_live(target)
            wanted = {a["name"] for a in target.get("agents", [])}
            # A removed agent loses its token now; if it comes back it gets a new one.
            removed = {a.name for a in live.agents} - wanted - {"owner"}
            for name in removed:
                self.store.revoke(name)
            # Nor does it keep its organization: a new agent under that name starts ungrouped.
            for r in self.store.db.execute("SELECT agent FROM org_members").fetchall():
                if r["agent"] not in wanted:
                    self.store.db.execute("DELETE FROM org_members WHERE agent=?", (r["agent"],))
            issued = {}
            for name in sorted(wanted):
                if not self.store.has_subject(name):
                    issued[name] = self.store.issue(name)
            revoked = self._recheck_open(self.store.live_mesh())
            self.store.audit(actor, "mesh.apply", plan_id=plan_id, changes=[c.line() for c in p.changes],
                             revoked_requests=revoked)
            self.store.db.commit()
            self.cond.notify_all()
        if issued or removed:
            self._save_tokens(issued, drop=removed)
        return 200, {"applied": plan_id, "digest": row["target"], "new_agent_tokens": sorted(issued),
                     "removed_agent_tokens": sorted(removed), "revoked_requests": revoked}

    def _recheck_open(self, mesh: Mesh) -> list[str]:
        """Requests the new mesh no longer allows stop here, before anyone runs them.

        A running one is left to finish: it was allowed when it started, and its
        worker (if removed) can no longer report, so it ends as lost.
        """
        revoked = []
        rows = self.store.db.execute(
            "SELECT id, frm, to_agent, kind, capability FROM requests WHERE status IN ('queued','pending_approval')"
        ).fetchall()
        for r in rows:
            d = policy.authorize(mesh, r["frm"], r["to_agent"], r["kind"], r["capability"], (), time.time())
            if not d.allowed:
                self.store.update(r["id"], status="denied", reason=f"revoked:{d.reason}")
                revoked.append(r["id"])
        return revoked

    def _save_tokens(self, issued: dict[str, str], drop: set[str] | frozenset = frozenset()) -> None:
        if not self.tokens_file:
            return
        with self.store.lock:
            data = json.loads(self.tokens_file.read_text(encoding="utf-8")) if self.tokens_file.exists() else {}
            data.update(issued)
            for name in drop:
                data.pop(name, None)
            self.tokens_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.tokens_file.with_name(f".{self.tokens_file.name}.{os.getpid()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, self.tokens_file)  # a reader never sees half a file

    def _sweep_lost(self) -> None:
        now = time.time()
        limits = {a.name: a.timeout_s for a in self.store.live_mesh().agents}
        rows = self.store.db.execute("SELECT id, to_agent, updated_at FROM requests WHERE status='running'").fetchall()
        lost = [r["id"] for r in rows if now - r["updated_at"] > limits.get(r["to_agent"], 0) + LOST_GRACE_S]
        for rid in lost:
            self.store.update(rid, status="failed", error="worker_lost: no result before the agent's timeout")
            self.store.audit("hub", "request.lost", id=rid)
        if lost:
            self.store.db.commit()
            self.cond.notify_all()

    # -- organizations ----------------------------------------------------
    # An organization groups agents (a company, a team, a client). It is shown
    # and filtered on, never consulted by policy: who may ask whom stays in
    # mesh.jsonc, changed only by plan + apply.
    def orgs(self) -> tuple[int, dict]:
        live = {a.name for a in self.store.live_mesh().agents}
        members: dict[str, list[str]] = {}
        for r in self.store.db.execute("SELECT agent, org FROM org_members ORDER BY agent"):
            if r["agent"] in live:
                members.setdefault(r["org"], []).append(r["agent"])
        rows = self.store.db.execute("SELECT * FROM orgs ORDER BY name COLLATE NOCASE").fetchall()
        return 200, {"orgs": [{**dict(r), "agents": members.get(r["id"], [])} for r in rows]}

    def _org_fields(self, body: dict, partial: bool) -> dict:
        out: dict[str, Any] = {}
        if "name" in body or not partial:
            name = body.get("name")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 60:
                raise BadRequest("name: 1 to 60 characters")
            out["name"] = name.strip()
        if "description" in body:
            d = body["description"]
            if not isinstance(d, str) or len(d) > 280:
                raise BadRequest("description: up to 280 characters")
            out["description"] = d.strip()
        if "color" in body:
            if not isinstance(body["color"], str) or not COLOR_RE.match(body["color"]):
                raise BadRequest("color: #rrggbb")
            out["color"] = body["color"].lower()
        if "agents" in body:
            agents = body["agents"]
            if not isinstance(agents, list) or not all(isinstance(a, str) for a in agents):
                raise BadRequest("agents: a list of agent names")
            live = {a.name for a in self.store.live_mesh().agents}
            unknown = sorted(set(agents) - live)
            if unknown:
                raise BadRequest(f"not in the live mesh: {', '.join(unknown)}")
            out["agents"] = sorted(set(agents))
        return out

    def _set_members(self, org: str, agents: list[str]) -> None:
        self.store.db.execute("DELETE FROM org_members WHERE org=?", (org,))
        for a in agents:  # an agent belongs to one organization: moving it here takes it from the other
            self.store.db.execute("INSERT OR REPLACE INTO org_members VALUES (?, ?)", (a, org))

    def org_create(self, who: str, body: dict) -> tuple[int, dict]:
        f = self._org_fields(body, partial=False)
        oid = body.get("id") or _slug(f["name"])
        if not isinstance(oid, str) or not ORG_ID_RE.match(oid):
            raise BadRequest("id: lowercase letters, digits and dashes")
        with self.store.lock:
            if self.store.db.execute("SELECT 1 FROM orgs WHERE id=?", (oid,)).fetchone():
                return 409, {"error": "org_exists", "id": oid}
            n = self.store.db.execute("SELECT COUNT(*) FROM orgs").fetchone()[0]
            now = time.time()
            self.store.db.execute("INSERT INTO orgs VALUES (?, ?, ?, ?, ?, ?)",
                                  (oid, f["name"], f.get("description", ""), f.get("color", ORG_COLORS[n % len(ORG_COLORS)]), now, now))
            self._set_members(oid, f.get("agents", []))
            self.store.audit(who, "org.created", id=oid, name=f["name"], agents=f.get("agents", []))
            self.store.db.commit()
        return 201, {"id": oid}

    def org_update(self, who: str, oid: str, body: dict) -> tuple[int, dict]:
        f = self._org_fields(body, partial=True)
        with self.store.lock:
            if not self.store.db.execute("SELECT 1 FROM orgs WHERE id=?", (oid,)).fetchone():
                return 404, {"error": "not_found"}
            cols = {k: v for k, v in f.items() if k in ("name", "description", "color")}
            if cols:
                cols["updated_at"] = time.time()
                self.store.db.execute(f"UPDATE orgs SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?", (*cols.values(), oid))
            if "agents" in f:
                self._set_members(oid, f["agents"])
            self.store.audit(who, "org.updated", id=oid, fields=sorted(f))
            self.store.db.commit()
        return 200, {"id": oid}

    def org_delete(self, who: str, oid: str) -> tuple[int, dict]:
        with self.store.lock:
            if not self.store.db.execute("SELECT 1 FROM orgs WHERE id=?", (oid,)).fetchone():
                return 404, {"error": "not_found"}
            self.store.db.execute("DELETE FROM org_members WHERE org=?", (oid,))
            self.store.db.execute("DELETE FROM orgs WHERE id=?", (oid,))
            self.store.audit(who, "org.deleted", id=oid)
            self.store.db.commit()
        return 200, {"id": oid, "deleted": True}

    def directory(self, agent: str) -> tuple[int, dict]:
        return 200, {"agent": agent, "peers": policy.directory(self.store.live_mesh(), agent)}

    def create(self, frm: str, body: dict) -> tuple[int, dict]:
        to, kind = body.get("to"), body.get("kind", "consulta")
        content = body.get("content") or ""
        if not isinstance(to, str) or not isinstance(content, str) or not to or not content.strip():
            return 400, {"error": "to_and_content_required"}
        content = content.strip()
        if kind not in KINDS:
            return 400, {"error": "bad_request", "message": f"kind must be {' or '.join(KINDS)}"}
        if body.get("capability") is not None and not isinstance(body["capability"], str):
            return 400, {"error": "bad_request", "message": "capability must be a string"}
        bundle = body.get("bundle") or None
        _check_bundle(bundle)
        with self.store.lock:
            mesh = self.store.live_mesh()
            d = policy.authorize(mesh, frm, to, kind, body.get("capability"),
                                 self.store.recent_on_edge(frm, to, kind), time.time())
            if d.allowed and bundle and bundle.get("diff") and d.edge and not d.edge.share_diff:
                d = policy.Decision(False, "share_diff_disabled", d.edge, status=403)
            rid = new_request_id()
            status = "denied" if not d.allowed else ("pending_approval" if d.needs_approval else "queued")
            now = time.time()
            self.store.db.execute(
                "INSERT INTO requests (id, frm, to_agent, kind, capability, content, bundle, status, reason, approval, edge, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rid, frm, to, kind, body.get("capability"), content, json.dumps(bundle) if bundle else None,
                 status, d.reason, d.approval, d.edge.key if d.edge else None, now, now))
            action = "request.denied" if not d.allowed else ("request.would_deny" if d.reason == "would_deny" else "request.created")
            self.store.audit(frm, action, id=rid, to=to, kind=kind, reason=d.reason,
                             diff_bytes=len((bundle or {}).get("diff", "")))
            self.store.db.commit()
            self.cond.notify_all()
        if not d.allowed:
            return d.status, {"error": d.reason, "id": rid}
        return 202, {"id": rid, "status": status, "approval": d.approval}

    def get(self, who: str, rid: str) -> tuple[int, dict]:
        self._sweep_lost()
        r = self.store.request(rid)
        if not r:
            return 404, {"error": "not_found"}
        if who not in ("owner", r["from"], r["to"]):
            return 404, {"error": "not_found"}
        return 200, r

    def list(self, who: str, status: str | None) -> tuple[int, dict]:
        q, args = "SELECT * FROM requests", []
        clauses = []
        if who != "owner":
            clauses.append("(frm=? OR to_agent=?)")
            args += [who, who]
        if status:
            clauses.append("status=?")
            args.append(status)
        if clauses:
            q += " WHERE " + " AND ".join(clauses)
        rows = self.store.db.execute(q + " ORDER BY created_at DESC LIMIT 100", args).fetchall()
        return 200, {"requests": [{k: v for k, v in _row(r).items() if k not in ("bundle", "result")} for r in rows]}

    def decide(self, who: str, rid: str, approve: bool, note: str = "") -> tuple[int, dict]:
        with self.store.lock:
            r = self.store.request(rid)
            if not r:
                return 404, {"error": "not_found"}
            allowed = who == "owner" or (r["approval"] == "target" and who == r["to"])
            if not allowed:
                return 403, {"error": "not_an_approver"}
            if r["status"] != "pending_approval":
                return 409, {"error": "not_pending", "status": r["status"]}
            self.store.update(rid, status="queued" if approve else "denied", reason="approved" if approve else "rejected")
            self.store.audit(who, "request.approved" if approve else "request.rejected", id=rid, note=note[:MAX_NOTE])
            self.store.db.commit()
            self.cond.notify_all()
        return 200, {"id": rid, "status": "queued" if approve else "denied"}

    def cancel(self, who: str, rid: str) -> tuple[int, dict]:
        with self.store.lock:
            r = self.store.request(rid)
            if not r or who not in ("owner", r["from"]):
                return 404, {"error": "not_found"}
            if r["status"] not in OPEN:
                return 409, {"error": "not_open", "status": r["status"]}
            self.store.update(rid, status="cancelled")
            self.store.audit(who, "request.cancelled", id=rid)
            self.store.db.commit()
        return 200, {"id": rid, "status": "cancelled"}

    def claim(self, agent: str, wait: float) -> tuple[int, dict]:
        deadline = time.time() + max(0.0, min(wait, 30.0))
        with self.cond:
            if agent not in {a.name for a in self.store.live_mesh().agents}:
                return 403, {"error": "not_in_mesh"}
            self._sweep_lost()
            self.seen[agent] = time.time()
            self.waiting[agent] = self.waiting.get(agent, 0) + 1
            try:
                return self._claim_wait(agent, deadline)
            finally:
                self.waiting[agent] -= 1
                self.seen[agent] = time.time()

    def _claim_wait(self, agent: str, deadline: float) -> tuple[int, dict]:
        while True:
            row = self.store.db.execute(
                "SELECT * FROM requests WHERE to_agent=? AND status='queued' ORDER BY created_at LIMIT 1",
                (agent,)).fetchone()
            if row:
                self.store.update(row["id"], status="running")
                self.store.audit(agent, "request.claimed", id=row["id"])
                self.store.db.commit()
                return 200, {**_row(row), "status": "running"}
            left = deadline - time.time()
            if left <= 0:
                return 204, {}
            self.cond.wait(timeout=left)

    def progress(self, agent: str, rid: str, note: str) -> tuple[int, dict]:
        with self.store.lock:
            r = self.store.request(rid)
            if not r or r["to"] != agent:
                return 404, {"error": "not_found"}
            if r["status"] != "running":
                return 409, {"error": "not_running", "status": r["status"]}
            items = (r.get("progress") or []) + [{"at": time.time(), "note": note[:MAX_NOTE]}]
            self.store.update(rid, progress=json.dumps(items[-50:]))
            self.store.db.commit()
        return 200, {"ok": True}

    def finish(self, agent: str, rid: str, body: dict) -> tuple[int, dict]:
        with self.store.lock:
            r = self.store.request(rid)
            if not r or r["to"] != agent:
                return 404, {"error": "not_found"}
            if r["status"] != "running":
                return 409, {"error": "not_running", "status": r["status"]}
            ok = not body.get("error")
            if ok and not isinstance(body.get("result"), (dict, type(None))):
                return 400, {"error": "bad_request", "message": "result must be an object"}
            if ok:
                _check_bundle((body.get("result") or {}).get("bundle"))
            self.store.update(rid, status="completed" if ok else "failed",
                              result=json.dumps(body.get("result")) if ok else None,
                              error=None if ok else str(body["error"])[:2000])
            res = body.get("result") or {}
            self.store.audit(agent, "request.completed" if ok else "request.failed", id=rid,
                             diff_bytes=len(((res.get("bundle") or {}).get("diff")) or ""))
            self.store.db.commit()
            self.cond.notify_all()
        return 200, {"id": rid, "status": "completed" if ok else "failed"}


def make_handler(hub: Hub):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"orquesta-mesh/{__version__}"

        def log_message(self, fmt, *args):  # quiet; the audit log is the record
            if os.environ.get("MESH_HUB_VERBOSE"):
                super().log_message(fmt, *args)

        def _send(self, status: int, body: dict | None) -> None:
            data = b"" if status == 204 else json.dumps(body or {}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if data:
                self.wfile.write(data)

        def _token(self) -> str | None:
            auth = self.headers.get("Authorization", "")
            return auth[7:].strip() if auth.lower().startswith("bearer ") else None

        def _who(self) -> str | None:
            return hub.who(self._token())

        def _static(self, parts: list[str]) -> None:
            name = parts[1] if len(parts) == 2 else "index.html"
            f = UI_DIR / name
            # Only plain file names that exist in the ui folder: no paths, no dot files.
            if len(parts) > 2 or "/" in name or name.startswith(".") or f.suffix not in UI_TYPES or not f.is_file():
                return self._send(404, {"error": "not_found"})
            data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", UI_TYPES[f.suffix])
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Security-Policy", UI_CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0:
                raise ValueError("bad_content_length")
            if n > MAX_BODY:
                raise ValueError("body_too_large")
            raw = self.rfile.read(n) if n else b"{}"
            return json.loads(raw or b"{}")

        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

        def _route(self, method: str) -> None:
            url = urlparse(self.path)
            parts = [p for p in url.path.split("/") if p]
            qs = {k: v[-1] for k, v in parse_qs(url.query).items()}
            if parts == ["health"]:
                return self._send(200, {"status": "ok", "version": __version__})
            if method == "GET" and not parts:
                self.send_response(302)
                self.send_header("Location", "/ui/")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            if method == "GET" and parts[:1] == ["ui"]:
                return self._static(parts)
            if method == "POST" and parts == ["ui", "session"]:
                try:
                    body = self._body()
                except (ValueError, json.JSONDecodeError):
                    return self._send(400, {"error": "bad_json"})
                return self._send(*hub.ui_exchange(body.get("code") if isinstance(body, dict) else None))
            who = self._who()
            if not who:
                return self._send(401, {"error": "unauthorized"})
            try:
                body = self._body() if method == "POST" else {}
            except (ValueError, json.JSONDecodeError) as e:
                return self._send(400, {"error": str(e) or "bad_json"})
            if not isinstance(body, dict):
                return self._send(400, {"error": "bad_json", "message": "the body must be a JSON object"})
            with hub.store.lock:  # one sqlite connection; claim() releases it while it waits
                try:
                    status, out = self.dispatch(method, parts[1:] if parts[:1] == ["v1"] else [None], who, qs, body)
                except (BadRequest, ValueError, TypeError) as e:
                    hub.store.db.rollback()  # never leave half a change for the next commit
                    status, out = 400, {"error": "bad_request", "message": str(e)[:200]}
                except Exception:
                    hub.store.db.rollback()
                    status, out = 500, {"error": "internal"}
            self._send(status, out)

        def dispatch(self, m, p, who, qs, body):
            owner = who == "owner"
            if m == "POST" and p == ["ui", "code"]:
                return hub.ui_code(who)
            if m == "POST" and p == ["ui", "signout"]:
                return hub.ui_signout(self._token() or "")
            if p[:1] == ["orgs"] and not owner:
                return 403, {"error": "owner_only"}
            if m == "GET" and p == ["orgs"]:
                return hub.orgs()
            if m == "POST" and p == ["orgs"]:
                return hub.org_create(who, body)
            if m == "POST" and len(p) == 2 and p[0] == "orgs":
                return hub.org_update(who, p[1], body)
            if m == "POST" and len(p) == 3 and p[0] == "orgs" and p[2] == "delete":
                return hub.org_delete(who, p[1])
            if m == "GET" and p == ["presence"]:
                return hub.presence() if owner else (403, {"error": "owner_only"})
            if m == "GET" and p == ["mesh"]:
                return hub.export(who)
            if m == "POST" and p == ["mesh", "plan"]:
                return hub.plan(who, body.get("mesh") or {}) if owner else (403, {"error": "owner_only"})
            if m == "POST" and p == ["mesh", "apply"]:
                return hub.apply(who, body.get("plan_id", ""), bool(body.get("confirm"))) if owner else (403, {"error": "owner_only"})
            if m == "GET" and p == ["directory"]:
                agent = qs.get("agent", who)
                return hub.directory(agent) if owner or agent == who else (403, {"error": "owner_only"})
            if m == "GET" and p == ["audit"]:
                return (200, {"audit": hub.store.audit_log(int(qs.get("limit", 100)))}) if owner else (403, {"error": "owner_only"})
            if m == "POST" and p == ["requests"]:
                return (403, {"error": "agents_only"}) if owner else hub.create(who, body)
            if m == "GET" and p == ["requests"]:
                return hub.list(who, qs.get("status"))
            if m == "GET" and p == ["inbox"]:
                return hub.claim(who, float(qs.get("wait", 0)))
            if len(p) == 2 and p[0] == "requests" and m == "GET":
                return hub.get(who, p[1])
            if len(p) == 3 and p[0] == "requests" and m == "POST":
                rid, act = p[1], p[2]
                if act in ("approve", "deny"):
                    return hub.decide(who, rid, act == "approve", str(body.get("note") or ""))
                if act == "cancel":
                    return hub.cancel(who, rid)
                if act == "progress":
                    return hub.progress(who, rid, str(body.get("note", "")))
                if act == "result":
                    return hub.finish(who, rid, body)
            return 404, {"error": "no_route"}

    return Handler


def open_hub(root: Path) -> tuple[Hub, str | None]:
    """Open (or create) the hub state in ``root/.mesh``. Returns the owner token on first start."""
    state = root / ".mesh"
    state.mkdir(parents=True, exist_ok=True)
    state.chmod(0o700)
    try:  # tokens live here: never let `git add -A` pick them up
        from .context import ignore_mesh_dir

        ignore_mesh_dir(root)
    except Exception:
        pass
    store = Store(state / "hub.db")
    hub = Hub(store, tokens_file=state / "tokens.json")
    owner = None
    if not store.has_subject("owner"):
        owner = store.issue("owner")
        hub._save_tokens({"owner": owner})
    return hub, owner


def serve(root: Path, host: str = "127.0.0.1", port: int = 8790) -> tuple[ThreadingHTTPServer, Hub]:
    hub, _ = open_hub(root)
    httpd = ThreadingHTTPServer((host, port), make_handler(hub))
    httpd.daemon_threads = True
    return httpd, hub
