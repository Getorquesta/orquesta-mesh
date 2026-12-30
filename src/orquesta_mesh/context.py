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
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

MAX_DIFF_BYTES = 2_000_000
SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}\Z")
# Never ship these, whatever the requester has lying around.
SECRET_GLOBS = (".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*", ".npmrc", ".netrc")
# Build output and caches: noise in a diff even when a repo forgot to ignore them.
JUNK_GLOBS = ("__pycache__/**", "*.pyc", "node_modules/**", ".venv/**", ".pytest_cache/**", ".DS_Store",
              ".mesh/**", ".next/**", "dist/**", "build/**", "*.egg-info/**")


class ContextError(RuntimeError):
    pass


class ApplyConflict(ContextError):
    """The diff was applied, but some files hold conflict markers to resolve."""

    def __init__(self, files: list[str]):
        super().__init__(f"applied with conflicts in {', '.join(files)}: resolve the <<<<<<< markers")
        self.files = files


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
        return f"{len(files)} file(s), {_nbytes(self.diff)} bytes" if files else "no code changes"


def _nbytes(text: str) -> int:
    # A diff of a file that is not UTF-8 holds surrogate escapes (see git()).
    return len(text.encode("utf-8", "surrogateescape"))


def git(cwd: str | Path, *args: str, env: dict | None = None, input: str | None = None,
        check: bool = True, timeout: float | None = None) -> str:
    full_env = {**os.environ, **(env or {})}
    full_env.setdefault("GIT_TERMINAL_PROMPT", "0")
    try:
        # Bytes, not text=True: text mode translates newlines on Windows (CRLF read
        # as LF, LF written as CRLF), which corrupts a diff on its way back into
        # `git apply`. surrogateescape round-trips files that are not UTF-8.
        p = subprocess.run(["git", *args], cwd=str(cwd), env=full_env,
                           input=None if input is None else input.encode("utf-8", "surrogateescape"),
                           capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise ContextError(f"git {args[0]} timed out after {timeout:.0f}s") from e
    out = p.stdout.decode("utf-8", "surrogateescape")
    if check and p.returncode != 0:
        err = p.stderr.decode("utf-8", "replace").strip()
        raise ContextError(f"git {' '.join(args)}: {err or out.strip()}")
    return out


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
    return bool(sha and SHA_RE.match(sha)) and subprocess.run(
        ["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=str(path),
        capture_output=True).returncode == 0


def diff_files(diff: str) -> list[str]:
    out = []
    for line in diff.splitlines():
        if line.startswith("diff --git a/"):
            out.append(line.split(" b/", 1)[-1])
    return out


def _excludes(junk: bool = True) -> list[str]:
    return [f":(exclude,glob)**/{g}" for g in (*SECRET_GLOBS, *(JUNK_GLOBS if junk else ()))]


def _stage(top: str | Path, env: dict | None = None) -> None:
    """Stage the whole tree: secrets never, build junk only if git already tracks it.

    A repository that commits ``build/`` or ``dist/`` (or a source package named
    ``build``) keeps those changes; untracked junk stays out of the diff.
    """
    git(top, "add", "-A", "--", ".", *_excludes(), env=env)
    git(top, "add", "-u", "--", ".", *_excludes(junk=False), env=env)


def shared_base(path: str | Path) -> str | None:
    """The newest commit of HEAD's history that a remote already has.

    The other side can only start from a commit it has. Work committed locally
    but not pushed yet must travel in the diff, so the base steps back past it.
    With no remotes (one machine, one repository) that is simply HEAD.
    """
    h = head(path)
    if h is None or not git(path, "for-each-ref", "--count=1", "refs/remotes").strip():
        return h
    local_only = git(path, "rev-list", "--topo-order", "HEAD", "--not", "--remotes").split()
    if not local_only:
        return h
    parents = git(path, "rev-list", "--parents", "-n", "1", local_only[-1]).split()[1:]
    return parents[0] if parents else h  # history never shared with the remote: best effort


def capture(workdir: str | Path, state: State | None = None, origin: str = "",
            base: str | None = None) -> Bundle:
    """Snapshot your work as a diff the other side can apply.

    The diff runs from ``base`` (by default the newest commit a remote already
    has, see :func:`shared_base`) to the working tree: unpushed commits,
    staged and unstaged changes, and untracked files.
    """
    workdir = Path(workdir)
    if not is_repo(workdir):
        raise ContextError(f"{workdir} is not a git repository; a diff needs one")
    base = base or shared_base(workdir)
    if base is None:
        raise ContextError(f"{workdir} has no commits yet; commit once so both sides share a base")
    top = Path(git(workdir, "rev-parse", "--show-toplevel").strip())
    real_index = Path(git(workdir, "rev-parse", "--git-path", "index").strip())
    if not real_index.is_absolute():
        real_index = top / real_index
    with tempfile.TemporaryDirectory(prefix="mesh-idx-") as tmp:
        idx = Path(tmp) / "index"
        if real_index.exists():
            # copy2 keeps the index's mtime: git compares it with each entry's
            # mtime to catch same-size edits made in the same tick ("racy git").
            # A fresh mtime would make those edits look clean and drop them.
            shutil.copy2(real_index, idx)
        env = {"GIT_INDEX_FILE": str(idx)}
        _stage(top, env)
        diff = git(top, "diff", "--cached", "--binary", base, "--", ".", *_excludes(junk=False), env=env)
    if _nbytes(diff) > MAX_DIFF_BYTES:
        raise ContextError(f"diff is {_nbytes(diff)} bytes, over the {MAX_DIFF_BYTES} cap")
    st = state or State()
    if not st.files:
        st.files = diff_files(diff)
    return Bundle(state=st, base=base, diff=diff, origin=origin)


def _escaping_links(top: Path, diff: str) -> list[str]:
    """Paths the diff touched that are now symlinks leading out of the repository (or into its .git)."""
    # git's own parser names the files: "<added>\\t<deleted>\\t<path>", NUL separated.
    stat = git(top, "apply", "--numstat", "-z", "-", input=diff)
    root = Path(os.path.realpath(top))
    out = []
    for rec in stat.split("\0"):
        path = rec.split("\t", 2)[-1]
        if not path or not (top / path).is_symlink():
            continue
        target = Path(os.path.realpath(top / path))
        if root not in (target, *target.parents) or target.relative_to(root).parts[:1] == (".git",):
            out.append(path)
    return out


def _refuse_escaping_links(top: Path, diff: str, *, undo: bool) -> None:
    bad = _escaping_links(top, diff)
    if not bad:
        return
    try:
        if not undo:
            raise ContextError("merged, so it cannot be reversed as a whole")
        git(top, "apply", "-R", "--whitespace=nowarn", "--binary", "-", input=diff)
    except ContextError:
        for path in bad:
            (top / path).unlink()
    raise ContextError(f"the diff links outside the repository: {', '.join(bad)}")


def apply(workdir: str | Path, diff: str, *, check_only: bool = False) -> list[str]:
    """Apply a bundle diff to a working tree (3-way when possible). Returns touched files."""
    if not diff.strip():
        return []
    # Paths in the diff are relative to the repository root; applied from a
    # subfolder, git would silently skip every file outside it.
    top = Path(git(workdir, "rev-parse", "--show-toplevel").strip())
    args = ["apply", "--whitespace=nowarn", "--binary"]
    if check_only:
        args.append("--check")
    merged = False
    try:
        git(top, *args, "-", input=diff)
    except ContextError:
        # Their tree moved since the base: a 3-way merge can still place it
        # (it stages the result, and leaves conflict markers if it must).
        merged = True
        try:
            git(top, *args, "--3way", "-", input=diff)
        except ContextError as e:
            if check_only:
                raise
            _refuse_escaping_links(top, diff, undo=False)
            conflicted = git(top, "diff", "--name-only", "--diff-filter=U", check=False).split()
            if conflicted:
                raise ApplyConflict(conflicted) from e
            raise
    if not check_only:
        _refuse_escaping_links(top, diff, undo=not merged)
    return diff_files(diff)


@dataclass
class Workspace:
    """A git worktree a request runs in, so it never touches the target's own checkout."""

    path: Path
    repo: Path
    branch: str
    start: str  # commit the result diff is measured against
    missing_base: str | None = None  # the requester's base, when this repo doesn't have it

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
    base = missing = None
    if incoming and incoming.base:
        if not has_commit(repo, incoming.base) and git(repo, "remote").strip():
            try:  # they pushed it and we haven't fetched yet
                git(repo, "fetch", "-q", "--all", timeout=60)
            except ContextError:
                pass
        if has_commit(repo, incoming.base):
            base = incoming.base
        else:
            missing = incoming.base
    base = base or head(repo)
    if base is None:
        raise ContextError(f"{repo} has no commits")
    branch = f"mesh/{request_id}"
    path = repo / ".mesh" / "worktrees" / request_id
    path.parent.mkdir(parents=True, exist_ok=True)
    _ignore_mesh_dir(repo)
    git(repo, "worktree", "add", "-q", "-b", branch, str(path), base)
    ws = Workspace(path=path, repo=repo, branch=branch, start=base, missing_base=missing)
    if incoming and incoming.diff.strip():
        try:
            apply(path, incoming.diff)
            ws.start = commit_all(path, f"mesh: context from {incoming.origin or 'requester'}") or base
        except ContextError as e:
            ws.remove()  # no leaked worktree or branch for a request that cannot start
            raise ContextError(f"their work in progress does not apply here: {e}") from e
    return ws


def commit_all(path: str | Path, message: str) -> str | None:
    _stage(path)
    git(path, "-c", "user.name=orquesta-mesh", "-c", "user.email=mesh@localhost", "-c", "commit.gpgsign=false",
        "commit", "-q", "--no-verify", "--allow-empty", "-m", message)
    return head(path)


def ignore_mesh_dir(path: str | Path) -> None:
    """Keep every ``.mesh/`` (worktrees, the hub's database and tokens) out of git, wherever it is."""
    path = Path(path)
    if not is_repo(path):
        return
    top = Path(git(path, "rev-parse", "--show-toplevel").strip())
    exclude = Path(git(top, "rev-parse", "--git-path", "info/exclude").strip())
    if not exclude.is_absolute():
        exclude = top / exclude
    exclude.parent.mkdir(parents=True, exist_ok=True)
    text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if ".mesh/" not in text.splitlines():
        exclude.write_text(text + ("" if text.endswith("\n") or not text else "\n") + ".mesh/\n", encoding="utf-8")


_ignore_mesh_dir = ignore_mesh_dir
