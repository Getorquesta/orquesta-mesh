"""Engines: how each coding CLI is run headless for one request.

An engine gets a prompt and a folder and returns the agent's final answer.
Read-only (consulta) vs. may-edit (encargo) is passed to the CLI through its
own sandbox/approval flags; the git worktree around it is the second fence.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .model import Agent


class EngineError(RuntimeError):
    pass


@dataclass
class RunResult:
    output: str
    exit_code: int
    argv: list[str]


def build_argv(agent: Agent, kind: str, cwd: Path, last_message_file: Path | None = None) -> list[str]:
    """argv for one run. The prompt always goes on stdin (no argv length limits, nothing in `ps`)."""
    read_only = kind == "consulta"
    e = agent.engine
    if e == "claude":
        argv = ["claude", "-p", "--output-format", "text",
                "--permission-mode", "plan" if read_only else "acceptEdits"]
        if agent.model:
            argv += ["--model", agent.model]
        return argv
    if e == "codex":
        argv = ["codex", "exec", "--skip-git-repo-check", "-C", str(cwd),
                "-s", "read-only" if read_only else "workspace-write"]
        if agent.model:
            argv += ["-m", agent.model]
        if last_message_file:
            argv += ["-o", str(last_message_file)]
        return argv + ["-"]
    if e == "gemini":
        argv = ["gemini", "-o", "text", "--approval-mode", "plan" if read_only else "auto_edit",
                "-p", "Follow the instructions given on stdin."]
        if agent.model:
            argv += ["-m", agent.model]
        return argv
    if e == "kiro":
        argv = ["kiro-cli", "chat", "--no-interactive"]
        argv += ["--trust-tools=fs_read"] if read_only else ["--trust-all-tools"]
        return argv
    if e == "command":
        return list(agent.command or [])
    raise EngineError(f"unknown engine {e}")


def run(agent: Agent, prompt: str, cwd: Path, kind: str, extra_env: dict | None = None) -> RunResult:
    with tempfile.TemporaryDirectory(prefix="mesh-run-") as tmp:
        last = Path(tmp) / "last.txt" if agent.engine == "codex" else None
        argv = build_argv(agent, kind, cwd, last)
        if not shutil.which(argv[0]) and not Path(argv[0]).exists():
            raise EngineError(f"agent {agent.name}: `{argv[0]}` is not installed or not on PATH")
        env = {**os.environ, "MESH_AGENT": agent.name, "MESH_KIND": kind, **(extra_env or {})}
        if agent.engine == "gemini":
            env.setdefault("GEMINI_CLI_TRUST_WORKSPACE", "true")
        if agent.engine == "kiro":
            argv = argv + [prompt]  # kiro-cli has no stdin prompt mode
        try:
            p = subprocess.run(argv, cwd=str(cwd), env=env, input=None if agent.engine == "kiro" else prompt,
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=agent.timeout_s)
        except subprocess.TimeoutExpired:
            raise EngineError(f"agent {agent.name}: timed out after {agent.timeout_s}s") from None
        except OSError as exc:
            raise EngineError(f"agent {agent.name}: could not start `{argv[0]}`: {exc}") from None
        out = p.stdout
        if last and last.exists() and last.read_text(encoding="utf-8", errors="replace").strip():
            out = last.read_text(encoding="utf-8", errors="replace")
        if p.returncode != 0:
            tail = (p.stderr or p.stdout).strip()[-800:]
            raise EngineError(f"agent {agent.name}: {argv[0]} exited {p.returncode}: {tail}")
        return RunResult(output=out.strip(), exit_code=p.returncode, argv=argv)
