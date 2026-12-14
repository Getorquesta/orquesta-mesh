# Context bundles

A request can carry a **context bundle**, so the other agent starts where you are instead of
from a cold clone. A result carries one back.

```json
{
  "origin": "architect",
  "base": "3004304…",
  "state": {
    "summary": "spec in the docstring, two failing tests",
    "decisions": ["stdlib only"],
    "files": ["src/slugify.py", "test_slugify.py"],
    "open_questions": []
  },
  "diff": "diff --git a/src/slugify.py b/src/slugify.py\n…"
}
```

## Going out

`--share-diff` captures **your work in progress** as one `git diff --binary` from the `base`
to your working tree: commits you haven't pushed, staged and unstaged changes, and untracked files.

The `base` is the newest commit of your history that a remote already has, because that is
a commit the other side can start from. With no remote (everything on one machine) it is `HEAD`,
and `kickoff` uses `HEAD` whenever the target's repository already has it.

- It stages into a temporary `GIT_INDEX_FILE`, so your real index is never touched.
- The whole repository travels, even when the agent works in a subfolder of a monorepo.
- Never sent: `.env`, `.env.*`, `*.pem`, `*.key`, `id_rsa*`, `id_ed25519*`, `.npmrc`, `.netrc`,
  and anything your `.gitignore` ignores.
- Left out when untracked: `__pycache__`, `*.pyc`, `node_modules`, `.venv`, `.pytest_cache`,
  `.next`, `dist`, `build`, `*.egg-info`, `.mesh`. If git already tracks a `build/` or `dist/`
  (or a package with that name), its changes travel like any other file.
- Capped at 2 MB.

`--summary`, `--decision` (repeatable) fill `state`; `files` is derived from the diff.
State without a diff is fine too.

## On the other side

1. A worktree is created at `base`. If the repository doesn't have it, it runs `git fetch` once;
   if it still doesn't, the worktree starts at its own `HEAD`, the diff is applied 3-way, and the
   agent is told plainly that it may not see everything you see (the worker log says so too).
2. The incoming diff is applied and **committed** as `mesh: context from <requester>`.
3. The CLI runs there with a prompt that includes the request, the state, and a note that
   the requester's changes are already in the folder.
4. The result diff is measured **from that commit**, so it holds only the new work.

## Coming back

Because the result excludes what you sent, you can apply it on top of your still-uncommitted
work: `kickoff --apply`, `ask --apply`, or `result <id> --apply`. Applying tries a plain
`git apply` first (it leaves your index alone) and falls back to `--3way` when your tree has
moved on. If a 3-way merge leaves conflicts, the command names the files: the rest is applied,
and those hold `<<<<<<<` markers for you to resolve. On the worker, an incoming diff that cannot
be applied fails the request and leaves no worktree or branch behind.

The work is also on the target's branch `mesh/<id>`, as two commits (context, then result).
Push and merge that instead if you prefer.
