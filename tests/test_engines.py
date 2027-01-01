import subprocess

import pytest

from orquesta_mesh import engines
from orquesta_mesh.model import Agent


@pytest.mark.parametrize("engine", ["claude", "codex", "gemini", "kiro"])
def test_the_prompt_never_reaches_argv(tmp_path, monkeypatch, engine):
    seen = {}

    def fake_run(argv, **kw):
        seen.update(argv=argv, input=kw["input"])
        return subprocess.CompletedProcess(argv, 0, "ok", "")

    monkeypatch.setattr(engines.shutil, "which", lambda exe, *a, **k: exe)
    monkeypatch.setattr(engines.subprocess, "run", fake_run)
    engines.run(Agent("b", engine=engine), "PRIVATE-PROMPT", tmp_path, "consulta")
    assert seen["input"] == "PRIVATE-PROMPT"
    assert not any("PRIVATE-PROMPT" in a for a in seen["argv"])


def test_unknown_kind_does_not_run(tmp_path):
    with pytest.raises(engines.EngineError):
        engines.build_argv(Agent("b"), "Encargo", tmp_path)

def test_claude_consulta_argv(tmp_path):
    base = ["claude", "-p", "--output-format", "text", "--permission-mode", "plan"]
    assert engines.build_argv(Agent("b", engine="claude"), "consulta", tmp_path) == base
    agent = Agent("b", engine="claude", model="test-model")
    assert engines.build_argv(agent, "consulta", tmp_path) == base + ["--model", "test-model"]


def test_claude_encargo_argv(tmp_path):
    base = ["claude", "-p", "--output-format", "text", "--permission-mode", "acceptEdits"]
    assert engines.build_argv(Agent("b", engine="claude"), "encargo", tmp_path) == base
    agent = Agent("b", engine="claude", model="test-model")
    assert engines.build_argv(agent, "encargo", tmp_path) == base + ["--model", "test-model"]


def test_codex_consulta_argv(tmp_path):
    base = ["codex", "exec", "--skip-git-repo-check", "-C", str(tmp_path), "-s", "read-only"]
    assert engines.build_argv(Agent("b", engine="codex"), "consulta", tmp_path) == base + ["-"]
    agent = Agent("b", engine="codex", model="test-model")
    assert engines.build_argv(agent, "consulta", tmp_path) == base + ["-m", "test-model", "-"]


def test_codex_encargo_argv(tmp_path):
    base = ["codex", "exec", "--skip-git-repo-check", "-C", str(tmp_path), "-s", "workspace-write"]
    assert engines.build_argv(Agent("b", engine="codex"), "encargo", tmp_path) == base + ["-"]
    agent = Agent("b", engine="codex", model="test-model")
    assert engines.build_argv(agent, "encargo", tmp_path) == base + ["-m", "test-model", "-"]


def test_gemini_consulta_argv(tmp_path):
    base = ["gemini", "-o", "text", "--approval-mode", "plan",
            "-p", "Follow the instructions given on stdin."]
    assert engines.build_argv(Agent("b", engine="gemini"), "consulta", tmp_path) == base
    agent = Agent("b", engine="gemini", model="test-model")
    assert engines.build_argv(agent, "consulta", tmp_path) == base + ["-m", "test-model"]


def test_gemini_encargo_argv(tmp_path):
    base = ["gemini", "-o", "text", "--approval-mode", "auto_edit",
            "-p", "Follow the instructions given on stdin."]
    assert engines.build_argv(Agent("b", engine="gemini"), "encargo", tmp_path) == base
    agent = Agent("b", engine="gemini", model="test-model")
    assert engines.build_argv(agent, "encargo", tmp_path) == base + ["-m", "test-model"]


# The kiro engine currently does not pass agent.model to kiro-cli.
def test_kiro_consulta_argv(tmp_path):
    expected = ["kiro-cli", "chat", "--no-interactive", "--trust-tools=fs_read"]
    assert engines.build_argv(Agent("b", engine="kiro"), "consulta", tmp_path) == expected
    agent = Agent("b", engine="kiro", model="test-model")
    assert engines.build_argv(agent, "consulta", tmp_path) == expected


def test_kiro_encargo_argv(tmp_path):
    expected = ["kiro-cli", "chat", "--no-interactive", "--trust-all-tools"]
    assert engines.build_argv(Agent("b", engine="kiro"), "encargo", tmp_path) == expected
    agent = Agent("b", engine="kiro", model="test-model")
    assert engines.build_argv(agent, "encargo", tmp_path) == expected


# The command engine runs the configured argv as given; the worktree is its fence.
def test_command_consulta_argv(tmp_path):
    command = ["my-agent", "--flag", "argument with spaces"]
    agent = Agent("b", engine="command", command=command)
    argv = engines.build_argv(agent, "consulta", tmp_path)
    assert argv == command
    assert argv is not agent.command
    agent.model = "test-model"
    assert engines.build_argv(agent, "consulta", tmp_path) == command


def test_command_encargo_argv(tmp_path):
    command = ["my-agent", "--flag", "argument with spaces"]
    agent = Agent("b", engine="command", command=command)
    argv = engines.build_argv(agent, "encargo", tmp_path)
    assert argv == command
    assert argv is not agent.command
    agent.model = "test-model"
    assert engines.build_argv(agent, "encargo", tmp_path) == command
