import json

from click.testing import CliRunner

from orquesta_mesh.cli.main import cli


def test_graph_formats(tmp_path):
    mesh = {
        "name": "example",
        "agents": [
            {"name": "end", "engine": "codex"},
            {"name": "code-review", "engine": "claude"},
            {"name": "idle", "engine": "gemini"},
        ],
        "edges": [
            {"from": "end", "to": "code-review", "kind": "encargo"},
            {"from": "code-review", "to": "end", "kind": "consulta"},
        ],
    }
    (tmp_path / "mesh.jsonc").write_text(json.dumps(mesh))
    runner = CliRunner()
    args = ["graph", "--path", str(tmp_path)]
    default = runner.invoke(cli, args)
    assert default.exit_code == 0
    assert "code-review" in default.output
    assert runner.invoke(cli, args + ["--format", "tree"]).output == default.output

    diagram = runner.invoke(cli, args + ["--format", "mermaid"])
    assert diagram.exit_code == 0
    assert diagram.output.splitlines() == [
        "flowchart LR",
        '    n0["end (codex)"]',
        '    n1["code-review (claude)"]',
        '    n2["idle (gemini)"]',
        '    n0 -->|"encargo approval=owner"| n1',
        '    n1 -->|"consulta"| n0',
    ]
