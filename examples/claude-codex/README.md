# Claude Code ↔ Codex

`repo/` is a tiny project with a spec (`slugify()`'s docstring) and two failing tests.
The architect (Claude Code) hands the implementation to the builder (Codex) along with
its uncommitted work, then the builder asks the architect for a review.

```bash
cp -r repo /tmp/slug && cd /tmp/slug
mkdir team && cp -r <this folder>/{mesh.jsonc,agents,.gitignore} team/
echo "# slug" > README.md
git init -q && git add README.md team && git commit -qm init   # the spec stays uncommitted:
cd team                                                          # it is your work in progress

orquesta-mesh check

# 1. encargo with the spec attached; you approve it in the terminal
orquesta-mesh kickoff --from architect --to builder --encargo --share-diff --apply \
  --summary "spec in the docstring, tests in test_slugify.py" --decision "stdlib only" \
  "Implement slugify() so test_slugify.py passes. Do not change the tests."

# 2. consulta back, read-only
orquesta-mesh kickoff --from builder --to architect --share-diff \
  "Review slugify() against its docstring. Edge cases I missed?"
```

Running it on 2026-12-14, Codex implemented it in about 60 s (2 tests passing) and Claude's
review found that a first word longer than `max_len` is cut mid-word, and that a `-` exactly
at `max_len` drops a whole word.
