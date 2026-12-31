"""Mesh as code: compare the policy on disk with the one the hub runs.

``plan`` lists every change and binds it to both hashes; ``apply`` refuses a
plan whose base no longer matches what is live (someone changed it meanwhile).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Change:
    op: str  # add | remove | change
    what: str  # agent | edge | setting
    key: str
    before: Any = None
    after: Any = None
    risky: bool = False

    def line(self) -> str:
        sign = {"add": "+", "remove": "-", "change": "~"}[self.op]
        tail = ""
        if self.op == "change":
            tail = f"  {json.dumps(self.before, sort_keys=True)} -> {json.dumps(self.after, sort_keys=True)}"
        return f"{sign} {self.what} {self.key}{tail}"


@dataclass
class Plan:
    base: str
    target: str
    changes: list[Change] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.changes

    @property
    def risky(self) -> list[Change]:
        return [c for c in self.changes if c.risky]

    @property
    def id(self) -> str:
        return hashlib.sha256(f"{self.base}:{self.target}".encode()).hexdigest()[:12]


def _edge_key(e: dict) -> str:
    return f"{e['from']}->{e['to']}:{e['kind']}"


def _is_risky_edge(e: dict) -> bool:
    # An encargo that runs without anyone approving it = unattended code execution.
    return e.get("kind") == "encargo" and e.get("approval", "owner") == "none"


def diff(live: dict, wanted: dict, base: str, target: str) -> Plan:
    plan = Plan(base=base, target=target)
    for key in ("name", "enforce"):
        if live.get(key) != wanted.get(key):
            plan.changes.append(Change("change", "setting", key, live.get(key), wanted.get(key),
                                       risky=key == "enforce" and wanted.get(key) != "on"))

    la = {a["name"]: a for a in live.get("agents", [])}
    wa = {a["name"]: a for a in wanted.get("agents", [])}
    for n in sorted(wa.keys() - la.keys()):
        plan.changes.append(Change("add", "agent", n, after=wa[n]))
    for n in sorted(la.keys() - wa.keys()):
        plan.changes.append(Change("remove", "agent", n, before=la[n]))
    for n in sorted(la.keys() & wa.keys()):
        if la[n] != wa[n]:
            plan.changes.append(Change("change", "agent", n, la[n], wa[n]))

    le = {_edge_key(e): e for e in live.get("edges", [])}
    we = {_edge_key(e): e for e in wanted.get("edges", [])}
    for k in sorted(we.keys() - le.keys()):
        plan.changes.append(Change("add", "edge", k, after=we[k], risky=_is_risky_edge(we[k])))
    for k in sorted(le.keys() - we.keys()):
        plan.changes.append(Change("remove", "edge", k, before=le[k]))
    for k in sorted(le.keys() & we.keys()):
        if le[k] != we[k]:
            plan.changes.append(Change("change", "edge", k, le[k], we[k], risky=_is_risky_edge(we[k])))
    return plan
