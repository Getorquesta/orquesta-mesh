"""Validate the distributed mesh schema against JSONC fixtures and the CLI scaffold."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from jsonschema import Draft202012Validator

from orquesta_mesh import jsonc
from orquesta_mesh.cli.main import cli
from orquesta_mesh.model import load_project

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schema" / "mesh.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)


def test_schema_and_example_meshes():
    Draft202012Validator.check_schema(SCHEMA)
    paths = sorted((ROOT / "examples").rglob("mesh.jsonc"))
    assert paths
    for path in paths:
        VALIDATOR.validate(jsonc.load(path))
        load_project(path.parent)


def test_generated_mesh_schema_reference():
    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(cli, ["create", "mesh", "example"])
        assert result.exit_code == 0, result.output
        root = Path("example")
        cfg = jsonc.load(root / "mesh.jsonc")
        assert cfg["$schema"] == SCHEMA["$id"]
        VALIDATOR.validate(cfg)
        load_project(root)


@pytest.mark.parametrize("config", [
    {"enforce": "invalid"},
    {"agents": [{"name": "owner"}]},
    {"agents": [{"name": "test", "engine": "invalid"}]},
    {"agents": [{"name": "test", "engine": "command", "command": []}]},
    {"edges": [{"from": "a", "to": "b", "kind": "invalid"}]},
    {"edges": [{"from": "a", "to": "b", "approval": "invalid"}]},
])
def test_schema_rejects_invalid_fields(config):
    assert not VALIDATOR.is_valid(config)
