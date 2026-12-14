"""A mesh agent with no framework: prompt on stdin, answer on stdout.

The requester's diff is not pasted into the prompt: it is already applied in the
working directory, committed as "mesh: context from <requester>". Read it with git.
"""
import os
import subprocess
import sys
from pathlib import Path


def sent_files() -> list[str]:
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], capture_output=True, text=True).stdout.strip()

    if not git("log", "-1", "--format=%s").startswith("mesh: context from"):
        return []
    return git("diff", "--name-only", "HEAD~1", "HEAD").splitlines()


request = sys.stdin.read()
kind = os.environ.get("MESH_KIND", "consulta")
asker = os.environ.get("MESH_FROM", "someone")
files = sent_files()

if kind == "encargo":
    notes = Path("CHANGES.md")
    entry = f"- {asker}: changed {', '.join(files) or 'nothing'}\n"
    notes.write_text((notes.read_text() if notes.exists() else "# Changes\n\n") + entry)
    print(f"Added a line to CHANGES.md for {len(files)} file(s).")
else:
    print(f"{asker} sent {len(files)} file(s): {', '.join(files) or 'none'}.")
