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
