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

`--share-diff` captures **everything uncommitted** against `HEAD` (the `base`):
tracked changes, staged or not, and untracked files, as `git diff --binary`.

- It stages into a temporary `GIT_INDEX_FILE`, so your real index is never touched.
- Always excluded: `.env`, `.env.*`, `*.pem`, `*.key`, `id_rsa*`, `id_ed25519*`, `.npmrc`,
  `.netrc`, `__pycache__`, `*.pyc`, `node_modules`, `.venv`, `.pytest_cache`, `.next`, `dist`,
  `build`, `*.egg-info`, `.mesh`. Plus anything your `.gitignore` ignores.
- Capped at 2 MB.

`--summary`, `--decision` (repeatable) fill `state`; `files` is derived from the diff.
State without a diff is fine too.

## On the other side

1. A worktree is created at `base` (or at the target's `HEAD` if it doesn't have that commit).
2. The incoming diff is applied and **committed** as `mesh: context from <requester>`.
3. The CLI runs there with a prompt that includes the request, the state, and a note that
   the requester's changes are already in the folder.
4. The result diff is measured **from that commit**, so it holds only the new work.

## Coming back

Because the result excludes what you sent, you can apply it on top of your still-uncommitted
work: `kickoff --apply`, `ask --apply`, or `result <id> --apply`. Applying tries a plain
`git apply` first (it leaves your index alone) and falls back to `--3way` when your tree has
moved on.

The work is also on the target's branch `mesh/<id>`, as two commits (context, then result).
Push and merge that instead if you prefer.
