import json
import threading

import pytest

from orquesta_mesh import context
from orquesta_mesh.client import Client, HubError, apply_result, work_once
from orquesta_mesh.context import State
from orquesta_mesh.hub import serve
from orquesta_mesh.model import Agent, Edge, Mesh


@pytest.fixture
def hub(tmp_path):
    httpd, h = serve(tmp_path, "127.0.0.1", 0)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    tokens = lambda: json.loads((tmp_path / ".mesh" / "tokens.json").read_text())
    yield url, tokens, h
    httpd.shutdown()


def the_mesh(fake_agent, approval="owner"):
    return Mesh(agents=[Agent("architect"), Agent("builder", engine="command", command=fake_agent)],
                edges=[Edge("architect", "builder", "encargo", approval=approval),
                       Edge("builder", "architect", "consulta")])


def test_empty_hub_denies_everything(hub):
    url, tokens, _ = hub
    owner = Client(url, tokens()["owner"])
    with pytest.raises(HubError) as e:
        owner.ask("x", "hi")
    assert e.value.status == 403  # owner is not an agent


def test_name_only_plan_is_visible_and_safe(hub):
    url, tokens, _ = hub
    owner = Client(url, tokens()["owner"])
    wanted = Mesh(agents=[], name="renamed").to_dict()
    _, plan = owner.call("POST", "/v1/mesh/plan", {"mesh": wanted})
    assert not plan["empty"]
    assert plan["changes"] == ['~ setting name  "mesh" -> "renamed"']
    assert plan["risky"] == []

    owner.call("POST", "/v1/mesh/apply", {"plan_id": plan["plan_id"]})
    _, live = owner.call("GET", "/v1/mesh")
    assert live["name"] == "renamed"
    _, repeated = owner.call("POST", "/v1/mesh/plan", {"mesh": wanted})
    assert repeated["empty"]


def test_plan_apply_is_guarded(hub, fake_agent):
    url, tokens, _ = hub
    owner = Client(url, tokens()["owner"])
    _, p = owner.call("POST", "/v1/mesh/plan", {"mesh": the_mesh(fake_agent, approval="none").to_dict()})
    assert p["risky"] == ["+ edge architect->builder:encargo"]
    with pytest.raises(HubError) as e:
        owner.call("POST", "/v1/mesh/apply", {"plan_id": p["plan_id"]})
    assert e.value.status == 412
    # a plan made against an older live mesh is refused
    _, p2 = owner.call("POST", "/v1/mesh/plan", {"mesh": the_mesh(fake_agent).to_dict()})
    owner.call("POST", "/v1/mesh/apply", {"plan_id": p2["plan_id"]})
    with pytest.raises(HubError) as e:
        owner.call("POST", "/v1/mesh/apply", {"plan_id": p["plan_id"], "confirm": True})
    assert e.value.status == 409
    # agents cannot change the mesh
    with pytest.raises(HubError) as e:
        Client(url, tokens()["builder"]).call("POST", "/v1/mesh/plan", {"mesh": {}})
    assert e.value.status == 403


def test_encargo_with_diff_end_to_end(hub, fake_agent, repo):
    url, tokens, h = hub
    owner = Client(url, tokens()["owner"])
    _, p = owner.call("POST", "/v1/mesh/plan", {"mesh": the_mesh(fake_agent).to_dict()})
    _, out = owner.call("POST", "/v1/mesh/apply", {"plan_id": p["plan_id"]})
    assert out["new_agent_tokens"] == ["architect", "builder"]
    t = tokens()
    architect, builder = Client(url, t["architect"]), Client(url, t["builder"])

    # no edge builder->architect encargo
    with pytest.raises(HubError) as e:
        builder.ask("architect", "rewrite it", "encargo")
    assert e.value.body["error"] == "no_edge"

    (repo / "helpers.py").write_text("def double(x):\n    return 2 * x\n")
    bundle = context.capture(repo, state=State(summary="helpers first"), origin="architect")
    r = architect.ask("builder", "add mul()", "encargo", bundle=bundle)
    assert r["status"] == "pending_approval"

    # nothing to claim until approved; the requester cannot approve itself
    assert builder.claim(wait=0) is None
    with pytest.raises(HubError) as e:
        architect.call("POST", f"/v1/requests/{r['id']}/approve", {})
    assert e.value.status == 403
    owner.call("POST", f"/v1/requests/{r['id']}/approve", {})

    builder_agent = Agent("builder", engine="command", command=fake_agent)
    assert work_once(builder, builder_agent, repo, wait=1) == r["id"]

    done = architect.wait(r["id"], timeout=5, poll=0.1)
    assert done["status"] == "completed"
    assert done["progress"]  # worktree + engine notes
    assert context.diff_files(done["result"]["bundle"]["diff"]) == ["calc.py"]
    apply_result(repo, done["result"])
    assert "def mul" in (repo / "calc.py").read_text()

    # a third party cannot read it; the audit has the whole story
    actions = [a["action"] for a in owner.call("GET", "/v1/audit")[1]["audit"]]
    for a in ("mesh.apply", "request.denied", "request.created", "request.approved", "request.claimed", "request.completed"):
        assert a in actions


def test_rate_limit_and_consulta_runs_without_approval(hub, fake_agent, repo):
    url, tokens, _ = hub
    owner = Client(url, tokens()["owner"])
    m = the_mesh(fake_agent)
    m.edges[1].per_hour = 1
    _, p = owner.call("POST", "/v1/mesh/plan", {"mesh": m.to_dict()})
    owner.call("POST", "/v1/mesh/apply", {"plan_id": p["plan_id"]})
    t = tokens()
    builder, architect = Client(url, t["builder"]), Client(url, t["architect"])
    r = builder.ask("architect", "what is in calc.py?")
    assert r["status"] == "queued"
    with pytest.raises(HubError) as e:
        builder.ask("architect", "again?")
    assert e.value.status == 429
    arch = Agent("architect", engine="command", command=fake_agent)
    work_once(architect, arch, repo, wait=1)
    assert builder.get(r["id"])["result"]["output"] == "calc.py has: add"
    with pytest.raises(HubError):
        Client(url, "omesh_bogus").get(r["id"])


def test_unauthenticated_health_only(hub):
    url, _, _ = hub
    import urllib.request
    assert json.loads(urllib.request.urlopen(url + "/health").read())["status"] == "ok"
    with pytest.raises(HubError) as e:
        Client(url, "").call("GET", "/v1/mesh")
    assert e.value.status == 401


def test_rotate_token_cli(tmp_path):
    import json
    from click.testing import CliRunner
    from orquesta_mesh.cli.main import cli
    from orquesta_mesh.hub import open_hub

    hub, _ = open_hub(tmp_path)
    old = json.loads((tmp_path / ".mesh" / "tokens.json").read_text())["owner"]
    r = CliRunner().invoke(cli, ["rotate-token", "owner", "--path", str(tmp_path)])
    assert r.exit_code == 0, r.output
    new = json.loads((tmp_path / ".mesh" / "tokens.json").read_text())["owner"]
    assert new != old
    assert hub.store.subject(old) is None and hub.store.subject(new) == "owner"
    r = CliRunner().invoke(cli, ["rotate-token", "ghost", "--path", str(tmp_path)])
    assert r.exit_code != 0


def test_cli_output_is_not_parsed_as_markup():
    from rich.console import Console
    from orquesta_mesh.cli import main

    rec = Console(record=True, width=100)
    old = main.console
    main.console = rec
    try:
        main._show_result("check `slug[max_len] == \"-\"` and [red]this[/]", "", None, 3)
    finally:
        main.console = old
    text = rec.export_text()
    assert "slug[max_len]" in text and "[red]this[/]" in text


def _apply(owner, mesh, confirm=True):
    _, p = owner.call("POST", "/v1/mesh/plan", {"mesh": mesh.to_dict()})
    return owner.call("POST", "/v1/mesh/apply", {"plan_id": p["plan_id"], "confirm": confirm})[1]


def test_removing_an_agent_revokes_it(hub, fake_agent):
    url, tokens, _ = hub
    owner = Client(url, tokens()["owner"])
    _apply(owner, the_mesh(fake_agent, approval="none"))
    old = tokens()["builder"]
    architect = Client(url, tokens()["architect"])
    queued = architect.ask("builder", "build it", "encargo")["id"]

    out = _apply(owner, Mesh(agents=[Agent("architect")], edges=[]))
    assert out["removed_agent_tokens"] == ["builder"] and out["revoked_requests"] == [queued]
    assert "builder" not in tokens()
    with pytest.raises(HubError) as e:
        Client(url, old).claim(wait=0)
    assert e.value.status == 401
    assert owner.get(queued)["status"] == "denied"

    # coming back means a new token, never the old one
    _apply(owner, the_mesh(fake_agent, approval="none"))
    assert tokens()["builder"] != old


def test_removing_an_edge_stops_waiting_requests(hub, fake_agent):
    url, tokens, _ = hub
    owner = Client(url, tokens()["owner"])
    _apply(owner, the_mesh(fake_agent))
    pending = Client(url, tokens()["architect"]).ask("builder", "build it", "encargo")["id"]
    m = the_mesh(fake_agent)
    m.edges = [e for e in m.edges if e.kind != "encargo"]
    _apply(owner, m)
    r = owner.get(pending)
    assert r["status"] == "denied" and r["reason"].startswith("revoked")
    with pytest.raises(HubError) as e:  # cannot be approved into running any more
        owner.call("POST", f"/v1/requests/{pending}/approve", {})
    assert e.value.status == 409


def test_owner_is_a_reserved_agent_name():
    from orquesta_mesh.model import MeshConfigError
    with pytest.raises(MeshConfigError):
        Agent("owner")


def test_malformed_bodies_are_rejected_cleanly(hub, fake_agent):
    url, tokens, _ = hub
    owner = Client(url, tokens()["owner"])
    _apply(owner, the_mesh(fake_agent, approval="none"))
    architect, builder = Client(url, tokens()["architect"]), Client(url, tokens()["builder"])
    for bad in ({"to": "builder", "content": "x", "kind": "encargo", "bundle": {"state": "nope"}},
                {"to": ["builder"], "content": "x"}):
        with pytest.raises(HubError) as e:
            architect.call("POST", "/v1/requests", bad)
        assert e.value.status == 400
    with pytest.raises(HubError) as e:
        architect.call("POST", "/v1/requests", ["not", "an", "object"])
    assert e.value.status == 400
    with pytest.raises(HubError) as e:
        builder.call("GET", "/v1/inbox?wait=soon")
    assert e.value.status == 400

    rid = architect.ask("builder", "build it", "encargo")["id"]
    assert builder.claim(wait=0)["id"] == rid
    with pytest.raises(HubError) as e:
        builder.call("POST", f"/v1/requests/{rid}/result", {"result": "done"})
    assert e.value.status == 400
    assert owner.get(rid)["status"] == "running"  # nothing half-written
    builder.finish(rid, result={"output": "ok"})
    assert owner.get(rid)["status"] == "completed"


def test_lost_worker_fails_the_request(hub, fake_agent):
    url, tokens, h = hub
    owner = Client(url, tokens()["owner"])
    _apply(owner, the_mesh(fake_agent, approval="none"))
    rid = Client(url, tokens()["architect"]).ask("builder", "build it", "encargo")["id"]
    Client(url, tokens()["builder"]).claim(wait=0)
    with h.store.lock:  # the worker died an hour ago
        h.store.db.execute("UPDATE requests SET updated_at = updated_at - 7200 WHERE id=?", (rid,))
        h.store.db.commit()
    r = owner.get(rid)
    assert r["status"] == "failed" and r["error"].startswith("worker_lost")


def test_cancel_while_running_does_not_kill_the_worker(hub, fake_agent, repo):
    url, tokens, _ = hub
    owner = Client(url, tokens()["owner"])
    _apply(owner, the_mesh(fake_agent, approval="none"))
    architect, builder = Client(url, tokens()["architect"]), Client(url, tokens()["builder"])
    rid = architect.ask("builder", "build it", "encargo")["id"]

    class CancelOnClaim(Client):
        def claim(self, wait=0):
            job = super().claim(wait)
            architect.call("POST", f"/v1/requests/{rid}/cancel", {})
            return job

    logs = []
    agent = Agent("builder", engine="command", command=fake_agent)
    assert work_once(CancelOnClaim(url, tokens()["builder"]), agent, repo, wait=0, log=logs.append) == rid
    assert any("not taken" in m for m in logs)
    assert owner.get(rid)["status"] == "cancelled"


@pytest.mark.parametrize("enforce", ["on", "shadow", "off"])
def test_unknown_kind_is_refused(hub, fake_agent, enforce):
    url, tokens, h = hub
    m = the_mesh(fake_agent)
    m.enforce = enforce
    _apply(Client(url, tokens()["owner"]), m)
    with pytest.raises(HubError) as e:
        Client(url, tokens()["architect"]).call("POST", "/v1/requests", {"to": "builder", "kind": "Encargo", "content": "x"})
    assert e.value.status == 400
    assert h.store.db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0


@pytest.mark.parametrize("length", ["-1", "abc"])
def test_bad_content_length_is_answered(hub, length):
    import socket
    from urllib.parse import urlparse

    url, tokens, _ = hub
    u = urlparse(url)
    with socket.create_connection((u.hostname, u.port), timeout=5) as s:
        s.sendall(f"POST /v1/requests HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {tokens()['owner']}\r\n"
                  f"Content-Length: {length}\r\n\r\n".encode())
        assert b" 400 " in s.recv(4096).split(b"\r\n")[0]


@pytest.mark.parametrize("base", ["--detach", "-h", "main", "abc", "0" * 40 + "\n"])
def test_bundle_base_must_be_a_sha(hub, fake_agent, base):
    url, tokens, _ = hub
    _apply(Client(url, tokens()["owner"]), the_mesh(fake_agent))
    with pytest.raises(HubError) as e:
        Client(url, tokens()["architect"]).call(
            "POST", "/v1/requests", {"to": "builder", "kind": "encargo", "content": "x", "bundle": {"base": base, "diff": ""}})
    assert e.value.status == 400


def test_audit_is_bounded(hub, fake_agent):
    from orquesta_mesh.hub import MAX_AUDIT

    url, tokens, h = hub
    owner = Client(url, tokens()["owner"])
    _apply(owner, the_mesh(fake_agent))
    for _ in range(MAX_AUDIT + 5):
        h.store.audit("owner", "noise")
    h.store.db.commit()
    assert len(owner.call("GET", "/v1/audit?limit=-1")[1]["audit"]) == 1
    assert len(owner.call("GET", "/v1/audit?limit=999999")[1]["audit"]) == MAX_AUDIT
    rid = Client(url, tokens()["architect"]).ask("builder", "x", "encargo")["id"]
    owner.call("POST", f"/v1/requests/{rid}/deny", {"note": "n" * 10_000})
    last = owner.call("GET", "/v1/audit?limit=1")[1]["audit"][0]
    assert last["action"] == "request.rejected" and len(last["detail"]["note"]) == 500


def test_concurrent_calls_share_the_connection(hub, fake_agent):
    from concurrent.futures import ThreadPoolExecutor

    url, tokens, _ = hub
    _apply(Client(url, tokens()["owner"]), the_mesh(fake_agent))
    c = Client(url, tokens()["architect"])
    with ThreadPoolExecutor(16) as pool:
        assert {s for s, _ in pool.map(lambda _: c.call("GET", "/v1/requests"), range(300))} == {200}


def test_progress_only_while_running(hub, fake_agent):
    url, tokens, h = hub
    owner = Client(url, tokens()["owner"])
    _apply(owner, the_mesh(fake_agent))
    architect, builder = Client(url, tokens()["architect"]), Client(url, tokens()["builder"])
    rid = architect.ask("builder", "x", "encargo")["id"]
    owner.call("POST", f"/v1/requests/{rid}/approve", {})
    builder.call("GET", "/v1/inbox?wait=0")
    builder.call("POST", f"/v1/requests/{rid}/progress", {"note": "working"})
    builder.call("POST", f"/v1/requests/{rid}/result", {"error": "no"})
    with pytest.raises(HubError) as e:
        builder.call("POST", f"/v1/requests/{rid}/progress", {"note": "late"})
    assert e.value.status == 409
    assert [n["note"] for n in h.store.request(rid)["progress"]] == ["working"]


def test_a_recreated_agent_starts_without_organization(hub, fake_agent):
    url, tokens, _ = hub
    owner = Client(url, tokens()["owner"])
    _apply(owner, the_mesh(fake_agent))
    owner.call("POST", "/v1/orgs", {"name": "Core", "agents": ["builder"]})
    assert owner.call("GET", "/v1/orgs")[1]["orgs"][0]["agents"] == ["builder"]
    _apply(owner, Mesh(agents=[Agent("architect")], edges=[]))
    _apply(owner, the_mesh(fake_agent))
    assert owner.call("GET", "/v1/orgs")[1]["orgs"][0]["agents"] == []


def test_agents_read_only_their_own_details(hub, fake_agent):
    url, tokens, _ = hub
    mesh = the_mesh(fake_agent)
    mesh.agents[1].workdir = "/srv/builder"
    _apply(Client(url, tokens()["owner"]), mesh)

    def agents(token):
        return {a["name"]: a for a in Client(url, token).call("GET", "/v1/mesh")[1]["agents"]}

    full = agents(tokens()["owner"])
    assert full["builder"]["command"] == fake_agent and "workdir" in full["builder"]
    mine = agents(tokens()["architect"])
    assert mine["architect"] == full["architect"]
    assert not {"workdir", "command"} & mine["builder"].keys()
    # Everything else an agent needs to pick a peer is still there.
    hidden = {k: v for k, v in full["builder"].items() if k not in ("workdir", "command")}
    assert mine["builder"] == hidden
    whole, seen = (Client(url, t).call("GET", "/v1/mesh")[1] for t in (tokens()["owner"], tokens()["architect"]))
    assert (seen["edges"], seen["digest"]) == (whole["edges"], whole["digest"])

    me = Client(url, tokens()["architect"])
    assert me.call("GET", "/v1/directory")[1]["agent"] == "architect"
    assert me.call("GET", "/v1/directory?agent=architect")[1]["agent"] == "architect"
    with pytest.raises(HubError) as e:
        me.call("GET", "/v1/directory?agent=builder")
    assert e.value.status == 403
    assert Client(url, tokens()["owner"]).call("GET", "/v1/directory?agent=builder")[1]["agent"] == "builder"
