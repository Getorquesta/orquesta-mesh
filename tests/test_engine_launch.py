import sys

import pytest

from orquesta_mesh.engines import EngineError, run
from orquesta_mesh.model import Agent


def test_command_that_exists_but_cannot_start(tmp_path):
    program = tmp_path / "not-executable"
    program.write_text("not an executable")
    agent = Agent(name="reviewer", engine="command", command=[str(program), "private-arg"])
    with pytest.raises(EngineError, match="agent reviewer: could not start") as error:
        run(agent, "private-prompt", tmp_path, "consulta")
    assert program.name in str(error.value)
    assert "private-arg" not in str(error.value)
    assert "private-prompt" not in str(error.value)


def test_started_command_still_reports_exit_status(tmp_path):
    agent = Agent(name="reviewer", engine="command", command=[sys.executable, "-c", "raise SystemExit(7)"])
    with pytest.raises(EngineError, match="exited 7"):
        run(agent, "prompt", tmp_path, "consulta")
