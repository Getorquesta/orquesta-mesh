import pytest

from orquesta_mesh import jsonc
from orquesta_mesh.model import Agent, Edge, Mesh, MeshConfigError
from orquesta_mesh.plan import diff
from orquesta_mesh.policy import authorize, directory


def mesh(**kw):
    agents = [Agent("a"), Agent("b", engine="codex"), Agent("c", engine="gemini")]
    edges = kw.pop("edges", [Edge("a", "b", "encargo"), Edge("b", "a", "consulta", capabilities=["review"], per_hour=2)])
    return Mesh(agents=agents, edges=edges, **kw)


def test_jsonc_comments_and_trailing_commas():
    assert jsonc.loads('{"a": "x // not a comment", /* c */ "b": [1, 2,], // tail\n}') == {"a": "x // not a comment", "b": [1, 2]}


def test_deny_by_default():
    d = authorize(mesh(), "a", "c", "consulta")
    assert not d.allowed and d.reason == "no_edge" and d.status == 403


def test_kind_must_match_edge():
    assert authorize(mesh(), "a", "b", "encargo").allowed
    assert authorize(mesh(), "a", "b", "consulta").reason == "no_edge"


def test_encargo_defaults_to_owner_approval_consulta_to_none():
    assert authorize(mesh(), "a", "b", "encargo").approval == "owner"
    assert authorize(mesh(), "b", "a", "consulta", "review").approval == "none"


def test_capability_and_rate_limit():
    m = mesh()
    assert authorize(m, "b", "a", "consulta", "deploy").reason == "capability"
    d = authorize(m, "b", "a", "consulta", "review", recent=[100, 200], now=300)
    assert d.reason == "rate_limited" and d.status == 429
    assert authorize(m, "b", "a", "consulta", "review", recent=[100, 200], now=4000).allowed


def test_shadow_lets_through_and_marks():
    d = authorize(mesh(enforce="shadow"), "a", "c", "encargo")
    assert d.allowed and d.reason == "would_deny" and d.approval == "owner"


def test_off_still_holds_encargo_for_owner():
    d = authorize(mesh(enforce="off"), "c", "a", "encargo")
    assert d.allowed and d.approval == "owner"


def test_unknown_agent():
    assert authorize(mesh(), "a", "zz", "consulta").reason == "unknown_agent"


def test_config_errors():
    with pytest.raises(MeshConfigError):
        Mesh(agents=[Agent("a")], edges=[Edge("a", "b")])
    with pytest.raises(MeshConfigError):
        Edge("a", "a")
    with pytest.raises(MeshConfigError):
        Agent("Bad Name")
    with pytest.raises(MeshConfigError):
        Agent("x", engine="command")


def test_directory_lists_routes():
    peers = {p["name"]: p for p in directory(mesh(), "a")}
    assert peers["b"]["allowed"] == [{"kind": "encargo", "capabilities": [], "approval": "owner"}]
    assert peers["c"]["allowed"] == []


def test_plan_marks_unattended_encargo_risky():
    live = mesh()
    wanted = mesh(edges=[Edge("a", "b", "encargo", approval="none")])
    p = diff(live.to_dict(), wanted.to_dict(), live.digest(), wanted.digest())
    lines = [c.line() for c in p.changes]
    assert any(l.startswith("~ edge a->b:encargo") for l in lines)
    assert any(l.startswith("- edge b->a:consulta") for l in lines)
    assert [c.key for c in p.risky] == ["a->b:encargo"]
    same = diff(live.to_dict(), live.to_dict(), live.digest(), live.digest())
    assert same.empty


def test_unknown_kind_is_never_allowed():
    for enforce in ("on", "shadow", "off"):
        d = authorize(mesh(enforce=enforce), "a", "b", "Encargo")
        assert not d.allowed and d.status == 400
