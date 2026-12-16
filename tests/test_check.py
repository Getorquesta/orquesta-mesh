import json

from click.testing import CliRunner

from orquesta_mesh.cli.main import cli


def check(root, *agents):
    (root / "mesh.jsonc").write_text(json.dumps({"name": "example", "agents": list(agents)}))
    result = CliRunner().invoke(cli, ["check", "--path", str(root)])
    assert result.exit_code == 0, result.output
    # Undo the panel: borders and line wrapping depend on the terminal width.
    return " ".join(result.output.replace("│", " ").split())


def test_check_warns_when_a_workdir_is_not_in_a_git_repository(tmp_path):
    (tmp_path / "plain").mkdir()
    out = check(tmp_path,
                {"name": "script", "engine": "command", "command": ["true"], "workdir": "plain"},
                {"name": "coder", "engine": "claude", "workdir": "plain"},
                {"name": "lost", "engine": "command", "command": ["true"], "workdir": "nowhere"})
    assert out.count("git repository") == 2
    assert "every request will be refused" in out
    assert "encargos will be refused and consultas answered in place" in out
    assert out.count("does not exist") == 1


def test_check_accepts_a_subfolder_of_a_git_repository(tmp_path, repo):
    (repo / "pkg").mkdir()
    out = check(tmp_path, {"name": "script", "engine": "command", "command": ["true"], "workdir": "repo/pkg"})
    assert "Warnings" not in out
    assert "1 agents" in out
