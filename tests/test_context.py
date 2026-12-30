import json
import pytest

from orquesta_mesh import context
from orquesta_mesh.context import Bundle, State
from orquesta_mesh.model import Agent
from orquesta_mesh.runtime import Request, execute

from conftest import sh


def test_capture_includes_untracked_and_skips_secrets(repo):
    (repo / "calc.py").write_text("def add(a, b):\n    return b + a\n")
    (repo / "new.py").write_text("X = 1\n")
    (repo / ".env").write_text("SECRET=1\n")
    b = context.capture(repo, state=State(summary="swap"), origin="a")
    assert sorted(context.diff_files(b.diff)) == ["calc.py", "new.py"]
    assert "SECRET" not in b.diff
    assert b.base == sh(repo, "git", "rev-parse", "HEAD").strip()
    # the real index is untouched
    assert sh(repo, "git", "diff", "--cached", "--name-only") == ""


def test_bundle_roundtrip():
    b = Bundle(state=State("s", ["d"], ["f"], ["q"]), base="abc", diff="x", origin="o")
    assert Bundle.from_dict(b.to_dict()) == b


def test_encargo_runs_in_worktree_and_returns_only_new_work(repo, fake_agent):
    # requester has an uncommitted change: a new helper file
    (repo / "helpers.py").write_text("def double(x):\n    return 2 * x\n")
    incoming = context.capture(repo, state=State(summary="adding helpers", decisions=["keep add()"]), origin="a")
    req = Request(id="t1", frm="a", to="b", kind="encargo", content="add mul()", bundle=incoming)
    res = execute(Agent("b", engine="command", command=fake_agent), repo, req)

    # result diff = only what b did, measured after the incoming diff
    assert context.diff_files(res.bundle.diff) == ["calc.py"]
    assert "+def mul(a, b):" in res.bundle.diff
    assert "helpers.py" not in res.bundle.diff
    assert res.output == "added mul()"
    # b's own checkout and the requester's tree are untouched; work kept on a branch
    assert "mul" not in (repo / "calc.py").read_text()
    assert res.branch == "mesh/t1"
    log = sh(repo, "git", "log", "--format=%s", "mesh/t1")
    assert "mesh: t1 by b" in log and "mesh: context from a" in log
    assert not (repo / ".mesh" / "worktrees" / "t1").exists()

    # the requester applies it on top of its own uncommitted work
    context.apply(repo, res.bundle.diff)
    assert "def mul" in (repo / "calc.py").read_text()
    assert (repo / "helpers.py").exists()


def test_prompt_carries_state(repo, fake_agent, tmp_path):
    from orquesta_mesh.runtime import build_prompt

    b = Bundle(state=State(summary="mid-refactor", decisions=["no new deps"]), base="abc", diff="diff --git a/x b/x\n")
    p = build_prompt(Request("r", "a", "b", "encargo", "do it", bundle=b), Agent("b"), incoming_applied=True)
    assert "mid-refactor" in p and "no new deps" in p and "Already applied" in p


def test_consulta_leaves_nothing_behind(repo, fake_agent):
    req = Request(id="q1", frm="a", to="b", kind="consulta", content="what is in calc.py?")
    res = execute(Agent("b", engine="command", command=fake_agent), repo, req)
    assert res.output == "calc.py has: add"
    assert res.bundle.diff == ""
    assert "mesh/q1" not in sh(repo, "git", "branch", "--list")


def test_junk_is_not_shipped(repo):
    (repo / "__pycache__").mkdir()
    (repo / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"\0\1")
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "node_modules" / "pkg" / "index.js").write_text("x")
    (repo / "real.py").write_text("y = 2\n")
    assert context.diff_files(context.capture(repo).diff) == ["real.py"]


def test_apply_does_not_stage(repo):
    (repo / "calc.py").write_text("def add(a, b):\n    return b + a\n")
    d = context.capture(repo).diff
    sh(repo, "git", "checkout", "--", "calc.py")
    context.apply(repo, d)
    assert "b + a" in (repo / "calc.py").read_text()
    assert sh(repo, "git", "diff", "--cached", "--name-only") == ""


def _g(path, *args):
    import subprocess
    return subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=path, check=True,
                          capture_output=True, text=True).stdout.strip()


def _clones(tmp_path):
    seed = tmp_path / "seed"
    seed.mkdir()
    _g(seed, "init", "-q", "-b", "main")
    (seed / "a.txt").write_text("a\n")
    _g(seed, "add", "-A")
    _g(seed, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    _g(tmp_path, "clone", "-q", "--bare", str(seed), "origin.git")
    for name in ("A", "B"):
        _g(tmp_path, "clone", "-q", "origin.git", name)
        _g(tmp_path / name, "config", "user.name", "t")
        _g(tmp_path / name, "config", "user.email", "t@t")
    return tmp_path / "A", tmp_path / "B"


def test_unpushed_commits_travel_in_the_diff(tmp_path):
    from orquesta_mesh import context

    a, b = _clones(tmp_path)
    pushed = context.head(a)
    (a / "lib.py").write_text("def f():\n    return 1\n")
    _g(a, "add", "-A")
    _g(a, "commit", "-qm", "local only")
    (a / "wip.py").write_text("x = 1\n")
    bundle = context.capture(a, origin="A")
    assert bundle.base == pushed
    assert set(context.diff_files(bundle.diff)) == {"lib.py", "wip.py"}
    ws = context.open_workspace(b, "r1", bundle)
    try:
        assert ws.missing_base is None
        assert (ws.path / "lib.py").exists() and (ws.path / "wip.py").exists()
    finally:
        ws.remove()


def test_missing_base_is_reported(tmp_path):
    from orquesta_mesh import context

    a, b = _clones(tmp_path)
    bundle = context.capture(a, origin="A")
    bundle.base = "0" * 40
    ws = context.open_workspace(b, "r2", bundle)
    try:
        assert ws.missing_base == "0" * 40
    finally:
        ws.remove()


def test_no_remote_base_is_head(repo):
    from orquesta_mesh import context

    assert context.shared_base(repo) == context.head(repo)


def test_hub_state_is_ignored(repo):
    from orquesta_mesh.hub import open_hub

    sub = repo / "team"
    sub.mkdir()
    open_hub(sub)
    assert _g(repo, "status", "--porcelain", "--untracked-files=all", "--", "team") == ""


def test_tracked_build_folders_still_travel(repo):
    (repo / "build").mkdir()
    (repo / "build" / "gen.py").write_text("X = 1\n")
    sh(repo, "git", "add", "build/gen.py")
    sh(repo, "git", "commit", "-qm", "tracked build dir")
    (repo / "build" / "gen.py").write_text("X = 2\n")
    (repo / "dist").mkdir()
    (repo / "dist" / "out.js").write_text("junk\n")  # untracked junk stays out
    files = context.diff_files(context.capture(repo).diff)
    assert files == ["build/gen.py"]


def test_apply_from_a_subfolder_reaches_the_whole_repo(repo):
    (repo / "pkg").mkdir()
    (repo / "pkg" / "a.py").write_text("A = 1\n")
    (repo / "top.py").write_text("T = 1\n")
    d = context.capture(repo).diff
    sh(repo, "git", "clean", "-fdq")
    (repo / "pkg").mkdir()
    context.apply(repo / "pkg", d)
    assert (repo / "top.py").exists() and (repo / "pkg" / "a.py").exists()


def test_conflicting_context_leaves_no_worktree(repo):
    (repo / "calc.py").write_text("def add(a, b):\n    return 'theirs'\n")
    incoming = context.capture(repo, origin="x")
    sh(repo, "git", "checkout", "--", "calc.py")
    (repo / "calc.py").write_text("def add(a, b):\n    return 'ours'\n")
    sh(repo, "git", "commit", "-qam", "ours")
    incoming.base = sh(repo, "git", "rev-parse", "HEAD")  # same base, different line: a real conflict
    with pytest.raises(context.ContextError):
        context.open_workspace(repo, "r1", incoming)
    assert "mesh/r1" not in sh(repo, "git", "branch")
    assert not (repo / ".mesh" / "worktrees" / "r1").exists()


def test_apply_conflict_names_the_files(repo):
    (repo / "calc.py").write_text("def add(a, b):\n    return 'theirs'\n")
    d = context.capture(repo).diff
    sh(repo, "git", "checkout", "--", "calc.py")
    (repo / "calc.py").write_text("def add(a, b):\n    return 'ours'\n")
    sh(repo, "git", "commit", "-qam", "ours")
    with pytest.raises(context.ApplyConflict) as e:
        context.apply(repo, d)
    assert e.value.files == ["calc.py"]


def test_non_utf8_crlf_and_binary_round_trip(repo):
    # git runs with byte I/O: none of these may be mangled between capture and apply.
    cases = {"latin1.txt": (b"caf\xe9\n", b"caf\xe9 au lait\n"),
             "crlf.txt": (b"a\r\nb\r\n", b"a\r\nB\r\n"),
             "blob.bin": (b"\x00\x01\xff", b"\x00\x02\xff")}
    # Byte-exact comparison: keep git from converting line endings itself (Windows runners set autocrlf).
    sh(repo, "git", "config", "core.autocrlf", "false")
    for name, (before, _) in cases.items():
        (repo / name).write_bytes(before)
    sh(repo, "git", "add", ".")
    sh(repo, "git", "commit", "-qm", "fixtures")
    for name, (_, after) in cases.items():
        (repo / name).write_bytes(after)
    b = context.capture(repo)
    assert "bytes" in b.stat()
    wire = json.loads(json.dumps(b.to_dict()))
    sh(repo, "git", "checkout", "--", ".")
    context.apply(repo, wire["diff"])
    for name, (_, after) in cases.items():
        assert (repo / name).read_bytes() == after


def test_command_agent_refuses_a_folder_without_git(tmp_path):
    # No read-only mode and no worktree: a consulta would otherwise run in the real folder.
    (tmp_path / "keep.txt").write_text("untouched")
    req = Request(id="q2", frm="a", to="b", kind="consulta", content="anything")
    with pytest.raises(context.ContextError, match="needs a git repository"):
        execute(Agent("b", engine="command", command=["python", "-c", "open('keep.txt','w').write('x')"]), tmp_path, req)
    assert (tmp_path / "keep.txt").read_text() == "untouched"


def _link_diff(repo, name, target, touch=()):
    """The diff that adds a symlink, leaving the repo as it was."""
    try:
        (repo / name).symlink_to(target)
    except OSError:
        pytest.skip("no symlinks here")
    for f in touch:
        (repo / f).write_text("y\n")
    d = context.capture(repo).diff
    for f in (name, *touch):
        (repo / f).unlink()
    sh(repo, "git", "checkout", "--", ".")
    if "120000" not in d:
        pytest.skip("git does not track symlinks here")
    return d


@pytest.mark.parametrize("target", ["/etc", "../outside", ".git/config"])
def test_links_out_of_the_repo_are_refused(repo, target):
    d = _link_diff(repo, "notes", target, touch=["other.py"])
    with pytest.raises(context.ContextError):
        context.apply(repo, d)
    assert not (repo / "notes").is_symlink()
    assert sh(repo, "git", "status", "--porcelain") == ""
    incoming = Bundle(state=State(), base=context.head(repo), diff=d, origin="x")
    with pytest.raises(context.ContextError):
        context.open_workspace(repo, "link", incoming)
    assert not (repo / ".mesh" / "worktrees" / "link").exists()


def test_links_out_of_the_repo_are_refused_when_merging(repo):
    try:
        (repo / "notes").symlink_to("/etc")
    except OSError:
        pytest.skip("no symlinks here")
    (repo / "calc.py").write_text("def add(a, b):\n    return 'theirs'\n")
    d = context.capture(repo).diff
    (repo / "notes").unlink()
    (repo / "calc.py").write_text("def add(a, b):\n    return 'ours'\n")
    sh(repo, "git", "commit", "-qam", "ours")
    with pytest.raises(context.ContextError):
        context.apply(repo, d)
    assert not (repo / "notes").is_symlink()


def test_links_inside_the_repo_still_travel(repo):
    d = _link_diff(repo, "alias.py", "calc.py")
    context.apply(repo, d)
    assert (repo / "alias.py").is_symlink()


def test_only_a_sha_is_looked_up(repo):
    assert context.has_commit(repo, context.head(repo))
    assert not context.has_commit(repo, "main") and not context.has_commit(repo, "--help")
