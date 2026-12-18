"""Validate the distributed mesh schema against JSONC fixtures and the CLI scaffold."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from jsonschema import Draft202012Validator

from orquesta_mesh import jsonc
from orquesta_mesh.cli.main import cli
from orquesta_mesh.model import agent_from_dict, load_project

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schema" / "mesh.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)
AGENT_SCHEMA = json.loads((ROOT / "schema" / "agent.schema.json").read_text(encoding="utf-8"))
AGENT_VALIDATOR = Draft202012Validator(AGENT_SCHEMA)


def test_schema_and_example_meshes():
    Draft202012Validator.check_schema(SCHEMA)
    paths = sorted((ROOT / "examples").rglob("mesh.jsonc"))
    assert paths
    for path in paths:
        VALIDATOR.validate(jsonc.load(path))
        load_project(path.parent)


def test_schema_and_example_agents():
    Draft202012Validator.check_schema(AGENT_SCHEMA)
    paths = sorted((ROOT / "examples").glob("*/agents/*.jsonc"))
    assert paths
    for path in paths:
        config = jsonc.load(path)
        AGENT_VALIDATOR.validate(config)
        agent_from_dict(config, name=path.stem)


def test_agent_fields_match_inline_schema():
    inline = SCHEMA["$defs"]["agent"]
    assert {k: v for k, v in AGENT_SCHEMA["properties"].items() if k != "$schema"} == inline["properties"]
    assert AGENT_SCHEMA["allOf"] == inline["allOf"]
    assert AGENT_SCHEMA["additionalProperties"] == inline["additionalProperties"]


def test_agent_schema_reference_is_ignored():
    config = {"$schema": AGENT_SCHEMA["$id"], "engine": "codex"}
    AGENT_VALIDATOR.validate(config)
    assert agent_from_dict(config, name="builder") == agent_from_dict({"engine": "codex"}, name="builder")
    assert config["$schema"] == AGENT_SCHEMA["$id"]


def test_generated_mesh_schema_reference(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(cli, ["create", "mesh", "example"])
    assert result.exit_code == 0, result.output
    root = Path("example")
    cfg = jsonc.load(root / "mesh.jsonc")
    assert cfg["$schema"] == SCHEMA["$id"]
    VALIDATOR.validate(cfg)
    paths = sorted((root / "agents").glob("*.jsonc"))
    assert paths
    for path in paths:
        config = jsonc.load(path)
        assert config["$schema"] == AGENT_SCHEMA["$id"]
        AGENT_VALIDATOR.validate(config)
    load_project(root)


@pytest.mark.parametrize("config", [
    {"name": "owner"},
    {"engine": "unknown"},
    {"engine": "command", "command": []},
    {"engne": "codex"},
    {"$schema": 123},
])
def test_agent_schema_rejects_invalid_fields(config):
    assert not AGENT_VALIDATOR.is_valid(config)


@pytest.mark.parametrize("config", [
    {"enforce": "invalid"},
    {"agents": [{"name": "owner"}]},
    {"agents": [{"name": "test", "engine": "invalid"}]},
    {"agents": [{"name": "test", "engine": "command", "command": []}]},
    {"edges": [{"from": "a", "to": "b", "kind": "invalid"}]},
    {"edges": [{"from": "a", "to": "b", "approval": "invalid"}]},
    {"edges": [{"from": "a", "to": "b", "perhour": 20}]},
    {"edges": [{"from": "a", "to": "b", "aproval": "owner"}]},
])
def test_schema_rejects_invalid_fields(config):
    assert not VALIDATOR.is_valid(config)
