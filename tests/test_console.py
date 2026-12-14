"""The web console: sign-in by single-use code, presence, static files, organizations."""
import json
import threading
import urllib.error
import urllib.request

import pytest

from orquesta_mesh.client import Client, HubError
from orquesta_mesh.hub import serve
from orquesta_mesh.model import Agent, Edge, Mesh


@pytest.fixture
def hub(tmp_path):
    httpd, h = serve(tmp_path, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    tokens = lambda: json.loads((tmp_path / ".mesh" / "tokens.json").read_text())
    owner = Client(url, tokens()["owner"])
    mesh = Mesh(agents=[Agent("architect"), Agent("builder", engine="codex"), Agent("docs")],
                edges=[Edge("architect", "builder", "encargo")])
    _, p = owner.call("POST", "/v1/mesh/plan", {"mesh": mesh.to_dict()})
    owner.call("POST", "/v1/mesh/apply", {"plan_id": p["plan_id"], "confirm": True})
    yield url, tokens, owner
    httpd.shutdown()


def _post(url, body):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        r = urllib.request.urlopen(req)
        return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_console_signin_code_is_single_use(hub):
    url, tokens, owner = hub
    _, out = owner.call("POST", "/v1/ui/code")
    status, sess = _post(url + "/ui/session", {"code": out["code"]})
    assert status == 200 and sess["token"].startswith("omesh_ui_")
    assert _post(url + "/ui/session", {"code": out["code"]})[0] == 401  # used up
    assert _post(url + "/ui/session", {"code": "guess"})[0] == 401
    ui = Client(url, sess["token"])
    assert ui.call("GET", "/v1/requests")[0] == 200  # a console session acts as the owner
    ui.call("POST", "/v1/ui/signout")
    with pytest.raises(HubError) as e:
        ui.call("GET", "/v1/requests")
    assert e.value.status == 401


def test_only_the_owner_gets_a_code(hub):
    url, tokens, _ = hub
    with pytest.raises(HubError) as e:
        Client(url, tokens()["builder"]).call("POST", "/v1/ui/code")
    assert e.value.status == 403


def test_static_files_are_served_with_a_strict_policy(hub):
    url, _, _ = hub
    r = urllib.request.urlopen(url + "/")  # follows the redirect to /ui/
    assert r.headers["Content-Type"].startswith("text/html")
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert b"<html" in r.read()
    for bad in ("/ui/../hub.py", "/ui/%2e%2e%2fhub.py", "/ui/.secret", "/ui/a/b.js", "/ui/hub.py"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(url + bad)
        assert e.value.code == 404


def test_presence_follows_the_inbox(hub):
    url, tokens, owner = hub
    _, p = owner.call("GET", "/v1/presence")
    assert not p["agents"]["builder"]["online"]
    Client(url, tokens()["builder"]).call("GET", "/v1/inbox?wait=0")
    _, p = owner.call("GET", "/v1/presence")
    assert p["agents"]["builder"]["online"] and not p["agents"]["architect"]["online"]


def test_organizations_crud(hub):
    url, tokens, owner = hub
    _, o = owner.call("POST", "/v1/orgs", {"name": "Acme Corp", "agents": ["architect", "builder"]})
    assert o["id"] == "acme-corp"
    with pytest.raises(HubError) as e:
        owner.call("POST", "/v1/orgs", {"name": "Acme Corp"})
    assert e.value.status == 409
    owner.call("POST", "/v1/orgs", {"name": "Docs team", "agents": ["builder", "docs"], "color": "#3B82F6"})
    _, out = owner.call("GET", "/v1/orgs")
    by = {x["id"]: x for x in out["orgs"]}
    assert by["acme-corp"]["agents"] == ["architect"]  # builder moved to the other one
    assert by["docs-team"]["agents"] == ["builder", "docs"] and by["docs-team"]["color"] == "#3b82f6"
    owner.call("POST", "/v1/orgs/acme-corp", {"description": "the client", "name": "Acme"})
    owner.call("POST", "/v1/orgs/docs-team/delete")
    _, out = owner.call("GET", "/v1/orgs")
    assert [(x["id"], x["name"], x["description"]) for x in out["orgs"]] == [("acme-corp", "Acme", "the client")]
    _, audit = owner.call("GET", "/v1/audit")
    assert {"org.created", "org.updated", "org.deleted"} <= {a["action"] for a in audit["audit"]}


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "x" * 61}, {"name": "a", "color": "red"},
                                  {"name": "a", "agents": ["ghost"]}, {"name": "a", "agents": "builder"},
                                  {"name": "a", "id": "../x"}])
def test_organizations_reject_bad_input(hub, body):
    _, _, owner = hub
    with pytest.raises(HubError) as e:
        owner.call("POST", "/v1/orgs", body)
    assert e.value.status == 400


def test_agents_cannot_manage_organizations(hub):
    url, tokens, _ = hub
    with pytest.raises(HubError) as e:
        Client(url, tokens()["builder"]).call("GET", "/v1/orgs")
    assert e.value.status == 403
