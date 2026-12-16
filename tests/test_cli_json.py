import json
import threading

import pytest
from click.testing import CliRunner

from orquesta_mesh.cli.main import cli
from orquesta_mesh.client import Client
from orquesta_mesh.hub import serve
from orquesta_mesh.model import Agent, Edge, Mesh


@pytest.fixture
def hub(tmp_path, monkeypatch):
    httpd, _ = serve(tmp_path, "127.0.0.1", 0)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    monkeypatch.setenv("MESH_HUB", url)
    tokens = json.loads((tmp_path / ".mesh" / "tokens.json").read_text())
    yield tmp_path, tokens, url
    httpd.shutdown()


def apply_mesh(tmp_path, tokens, hub_url):
    owner = Client(hub_url, tokens["owner"])
    mesh = Mesh(
        agents=[Agent("architect"), Agent("builder", engine="command", command=["true"])],
        edges=[Edge("architect", "builder", "consulta")],
    )
    _, plan = owner.call("POST", "/v1/mesh/plan", {"mesh": mesh.to_dict()})
    owner.call("POST", "/v1/mesh/apply", {"plan_id": plan["plan_id"]})
    return owner


def test_requests_json(hub):
    tmp_path, tokens, url = hub
    apply_mesh(tmp_path, tokens, url)
    result = CliRunner().invoke(
        cli, ["requests", "--json", "--path", str(tmp_path), "--token", tokens["owner"]]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == []


def test_audit_json(hub):
    tmp_path, tokens, url = hub
    apply_mesh(tmp_path, tokens, url)
    result = CliRunner().invoke(
        cli, ["audit", "--json", "--path", str(tmp_path), "--token", tokens["owner"]]
    )
    assert result.exit_code == 0, result.output
    actions = [entry["action"] for entry in json.loads(result.output)]
    assert "mesh.apply" in actions


def test_directory_json(tmp_path):
    mesh = {
        "name": "example",
        "agents": [
            {"name": "architect", "engine": "claude"},
            {"name": "builder", "engine": "codex", "offers": ["implementation"]},
        ],
        "edges": [{"from": "architect", "to": "builder", "kind": "encargo"}],
    }
    (tmp_path / "mesh.jsonc").write_text(json.dumps(mesh))
    result = CliRunner().invoke(
        cli, ["directory", "--as", "architect", "--json", "--path", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    entries = json.loads(result.output)
    assert [entry["name"] for entry in entries] == ["builder"]
    assert entries[0]["offers"] == ["implementation"]
    assert entries[0]["allowed"][0]["kind"] == "encargo"
