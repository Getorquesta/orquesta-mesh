"""Context bundles: what travels with a request and comes back with a result.

A bundle is the requester's working state, so the other agent starts where
you are instead of from a cold clone:

* ``state``  - a short summary, decisions taken, files touched, open questions.
* ``diff``   - ``git diff --binary`` of everything uncommitted (untracked files
  included) against ``base``, the commit both sides can agree on.

Capturing never touches the real index: it stages into a throwaway
``GIT_INDEX_FILE``, the same trick a stash uses.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

MAX_DIFF_BYTES = 2_000_000
# Never ship these, whatever the requester has lying around.
SECRET_GLOBS = (".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*", ".npmrc", ".netrc")
# Build output and caches: noise in a diff even when a repo forgot to ignore them.
JUNK_GLOBS = ("__pycache__/**", "*.pyc", "node_modules/**", ".venv/**", ".pytest_cache/**", ".DS_Store",
              ".mesh/**", ".next/**", "dist/**", "build/**", "*.egg-info/**")


class ContextError(RuntimeError):
    pass


@dataclass
class State:
    summary: str = ""
    decisions: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)

    def empty(self) -> bool:
        return not (self.summary or self.decisions or self.files or self.open_questions)


@dataclass
class Bundle:
    state: State = field(default_factory=State)
    base: str | None = None
    diff: str = ""
    origin: str = ""  # agent that produced it

    def to_dict(self) -> dict[str, Any]:
        return {"state": asdict(self.state), "base": self.base, "diff": self.diff, "origin": self.origin}

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "Bundle":
        if not d:
            return cls()
        st = d.get("state") or {}
        return cls(state=State(summary=st.get("summary", ""), decisions=list(st.get("decisions", [])),
                               files=list(st.get("files", [])), open_questions=list(st.get("open_questions", []))),
                   base=d.get("base"), diff=d.get("diff", ""), origin=d.get("origin", ""))

    def stat(self) -> str:
        files = diff_files(self.diff)
        return f"{len(files)} file(s), {len(self.diff.encode())} bytes" if files else "no code changes"


def git(cwd: str | Path, *args: str, env: dict | None = None, input: str | None = None,
        check: bool = True) -> str:
    full_env = {**os.environ, **(env or {})}
    full_env.setdefault("GIT_TERMINAL_PROMPT", "0")
    p = subprocess.run(["git", *args], cwd=str(cwd), env=full_env, input=input,
                       capture_output=True, text=True)
    if check and p.returncode != 0:
        raise ContextError(f"git {' '.join(args)}: {p.stderr.strip() or p.stdout.strip()}")
    return p.stdout


def is_repo(path: str | Path) -> bool:
    try:
        return git(path, "rev-parse", "--is-inside-work-tree", check=True).strip() == "true"
    except (ContextError, FileNotFoundError, NotADirectoryError):
        return False


def head(path: str | Path) -> str | None:
    try:
        return git(path, "rev-parse", "HEAD").strip()
    except ContextError:
        return None


def has_commit(path: str | Path, sha: str) -> bool:
    return bool(sha) and subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=str(path),
                                        capture_output=True).returncode == 0


def diff_files(diff: str) -> list[str]:
    out = []
    for line in diff.splitlines():
        if line.startswith("diff --git a/"):
            out.append(line.split(" b/", 1)[-1])
    return out


def _excludes() -> list[str]:
    return [f":(exclude,glob)**/{g}" for g in (*SECRET_GLOBS, *JUNK_GLOBS)]


def capture(workdir: str | Path, state: State | None = None, origin: str = "",
            base: str | None = None) -> Bundle:
    """Snapshot uncommitted work (tracked + untracked) as a diff against ``base`` (HEAD)."""
    workdir = Path(workdir)
    if not is_repo(workdir):
        raise ContextError(f"{workdir} is not a git repository; a diff needs one")
    base = base or head(workdir)
    if base is None:
        raise ContextError(f"{workdir} has no commits yet; commit once so both sides share a base")
    top = Path(git(workdir, "rev-parse", "--show-toplevel").strip())
    real_index = Path(git(workdir, "rev-parse", "--git-path", "index").strip())
    if not real_index.is_absolute():
        real_index = top / real_index
    with tempfile.TemporaryDirectory(prefix="mesh-idx-") as tmp:
        idx = Path(tmp) / "index"
        if real_index.exists():
            shutil.copyfile(real_index, idx)
        env = {"GIT_INDEX_FILE": str(idx)}
        git(top, "add", "-A", "--", ".", *_excludes(), env=env)
        diff = git(top, "diff", "--cached", "--binary", base, "--", ".", *_excludes(), env=env)
    if len(diff.encode()) > MAX_DIFF_BYTES:
        raise ContextError(f"diff is {len(diff.encode())} bytes, over the {MAX_DIFF_BYTES} cap")
    st = state or State()
    if not st.files:
        st.files = diff_files(diff)
    return Bundle(state=st, base=base, diff=diff, origin=origin)


def apply(workdir: str | Path, diff: str, *, check_only: bool = False) -> list[str]:
    """Apply a bundle diff to a working tree (3-way when possible). Returns touched files."""
    if not diff.strip():
        return []
    args = ["apply", "--whitespace=nowarn", "--binary"]
    if check_only:
        args.append("--check")
    try:
        git(workdir, *args, "-", input=diff)
    except ContextError:
        # Their tree moved since the base: a 3-way merge can still place it
        # (it stages the result, and leaves conflict markers if it must).
        git(workdir, *args, "--3way", "-", input=diff)
    return diff_files(diff)


@dataclass
class Workspace:
    """A git worktree a request runs in, so it never touches the target's own checkout."""

    path: Path
    repo: Path
    branch: str
    start: str  # commit the result diff is measured against

    def result(self, origin: str) -> Bundle:
        return capture(self.path, origin=origin, base=self.start)

    def remove(self) -> None:
        git(self.repo, "worktree", "remove", "--force", str(self.path), check=False)
        git(self.repo, "branch", "-D", self.branch, check=False)


def open_workspace(repo: str | Path, request_id: str, incoming: Bundle | None) -> Workspace:
    """Create ``.mesh/worktrees/<id>`` at the shared base, apply the incoming diff and commit it.

    The result diff is then measured from that commit, so the requester (who
    already has those changes) can apply it on top of their own tree.
    """
    repo = Path(git(repo, "rev-parse", "--show-toplevel").strip())
    base = None
    if incoming and incoming.base and has_commit(repo, incoming.base):
        base = incoming.base
    base = base or head(repo)
    if base is None:
        raise ContextError(f"{repo} has no commits")
    branch = f"mesh/{request_id}"
    path = repo / ".mesh" / "worktrees" / request_id
    path.parent.mkdir(parents=True, exist_ok=True)
    _ignore_mesh_dir(repo)
    git(repo, "worktree", "add", "-q", "-b", branch, str(path), base)
    start = base
    if incoming and incoming.diff.strip():
        apply(path, incoming.diff)
        start = commit_all(path, f"mesh: context from {incoming.origin or 'requester'}") or base
    return Workspace(path=path, repo=repo, branch=branch, start=start)


def commit_all(path: str | Path, message: str) -> str | None:
    git(path, "add", "-A", "--", ".", *_excludes())
    git(path, "-c", "user.name=orquesta-mesh", "-c", "user.email=mesh@localhost", "-c", "commit.gpgsign=false",
        "commit", "-q", "--no-verify", "--allow-empty", "-m", message)
    return head(path)


def _ignore_mesh_dir(repo: Path) -> None:
    exclude = Path(git(repo, "rev-parse", "--git-path", "info/exclude").strip())
    if not exclude.is_absolute():
        exclude = repo / exclude
    exclude.parent.mkdir(parents=True, exist_ok=True)
    text = exclude.read_text() if exclude.exists() else ""
    if "/.mesh/" not in text.splitlines():
        exclude.write_text(text + ("" if text.endswith("\n") or not text else "\n") + "/.mesh/\n")
