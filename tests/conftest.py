import subprocess
import sys
import textwrap
from pathlib import Path

import pytest


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    """A git repo with one commit: a two-function module."""
    r = tmp_path / "repo"
    r.mkdir()
    sh(r, "git", "init", "-q", "-b", "main")
    sh(r, "git", "config", "user.email", "t@example.com")
    sh(r, "git", "config", "user.name", "t")
    sh(r, "git", "config", "commit.gpgsign", "false")
    (r / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    sh(r, "git", "add", "-A")
    sh(r, "git", "commit", "-q", "-m", "init")
    return r


@pytest.fixture
def fake_agent(tmp_path):
    """A 'coding CLI': reads the prompt on stdin, appends a function, answers."""
    script = tmp_path / "fake_agent.py"
    script.write_text(textwrap.dedent('''
        import os, sys, pathlib
        prompt = sys.stdin.read()
        pathlib.Path("prompt.seen").write_text(prompt) if os.environ.get("MESH_KIND") == "encargo" else None
        if os.environ.get("MESH_KIND") == "encargo":
            p = pathlib.Path("calc.py")
            p.write_text(p.read_text() + "\\ndef mul(a, b):\\n    return a * b\\n")
            os.remove("prompt.seen")
            print("added mul()")
        else:
            print("calc.py has: " + ", ".join(l.split("(")[0][4:] for l in open("calc.py") if l.startswith("def ")))
    '''))
    return [sys.executable, str(script)]
