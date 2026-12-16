# Contributing to orquesta-mesh

Thanks for taking a look. orquesta-mesh is small (about 2,500 lines of Python, two dependencies), so one afternoon is enough to find your way around and land a change.

## Where to start

- Issues labelled [`good first issue`](https://github.com/Getorquesta/orquesta-mesh/labels/good%20first%20issue) are scoped to a few hours and name the files to touch. Comment on one to say you're taking it, so two people don't do the same work.
- Larger ideas (a new engine, a protocol change, a new hub endpoint): open a [Discussion](https://github.com/Getorquesta/orquesta-mesh/discussions) or an issue first. The protocol in `docs/spec/protocol.md` is still alpha, but changes to it are worth agreeing on before writing code.
- Docs fixes and new examples are always welcome and need no prior issue.

## Set up

You need Python 3.10+, git and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Getorquesta/orquesta-mesh
cd orquesta-mesh
uv run --group dev pytest -q      # the whole suite runs in about 15 seconds
uv run orquesta-mesh --help       # the CLI from your checkout
```

You don't need Claude Code, Codex or any other agent CLI installed to work on the mesh itself: the tests use the `command` engine with small scripts.

## Map of the code

| File | What it does |
|------|--------------|
| `src/orquesta_mesh/model.py` | Loads and validates `mesh.jsonc` and `agents/*.jsonc` |
| `src/orquesta_mesh/policy.py` | Who may ask whom: the deny-by-default decision |
| `src/orquesta_mesh/plan.py` | `plan`: diff between the live mesh and the file, risky changes |
| `src/orquesta_mesh/engines.py` | How each CLI (claude, codex, gemini, kiro, command) is run headless |
| `src/orquesta_mesh/context.py` | Context bundles: summary, decisions and the git diff that travel with a request |
| `src/orquesta_mesh/runtime.py` / `local.py` | Running a request in a git worktree, locally |
| `src/orquesta_mesh/hub.py` / `client.py` | The hub (stdlib `http.server` + sqlite) and its client |
| `src/orquesta_mesh/cli/main.py` | Every CLI command |
| `src/orquesta_mesh/ui/` | The local web console (plain HTML/CSS/JS, no build step) |

## Making a change

1. Fork, branch from `main`.
2. Keep the change focused: one feature or fix per pull request.
3. Add or update a test in `tests/` for behaviour changes.
4. Run `uv run --group dev pytest -q`. CI runs the same suite on Linux, macOS and Windows with Python 3.10 and 3.13.
5. Update `README.md` or `docs/` if a command, flag or file format changed.
6. Open the pull request and fill in the template.

Style: follow the code around you. Type hints on new functions, no new runtime dependencies without discussing it first (the hub is stdlib-only on purpose), and code, comments and commit messages in English.

## Reviews

We aim to reply to every issue and pull request within 24 hours (weekdays) and to merge small, tested changes quickly, polishing afterwards if needed. If you've heard nothing in two days, ping the thread.

## Contributor rewards

We share rewards with contributors through a [DOB Protocol](https://home.dobprotocol.com) pool on Base.

- **Who:** the first 10 contributors with an approved, meaningful merged pull request. Contributors merged before this program started count towards the 10. Maintainers decide what is meaningful; a pull request opened only to collect the reward (typo-only edits, reformatting, generated filler) doesn't qualify.
- **What:** 50,000 of the pool's 1,000,000 shares (5%), once per person, however many pull requests you land.
- **How to receive it:** after your pull request is merged, comment your Base address on it from the GitHub account that opened it. Use a wallet you control, not an exchange deposit address: you claim from that same wallet. Share transfers can't be undone, so check the address. A GitHub comment is public and links your account to that address; use a fresh one if you'd rather keep them apart.
- **How it pays:** when we deposit USDC and open a round, each holder can claim their percentage of it, after a 0.5% platform fee. Only shares held when the round opens count. You need a little ETH on Base for gas, and have one year to claim.
- **No guarantees:** deposits are discretionary, and amounts and dates are not promised. This is a thank-you, not a salary, an investment or a share in the project.

The pool contract is [`0x78774C808eFf74DaD02a5E5Dd3De697D78Fd9057`](https://basescan.org/address/0x78774C808eFf74DaD02a5E5Dd3De697D78Fd9057). Its [page on DOB](https://home.dobprotocol.com/pool/0x78774C808eFf74DaD02a5E5Dd3De697D78Fd9057) is private: it opens once you hold shares and connect your wallet. We will never ask for your seed phrase or private key, or for a payment.

## Security

Please don't open a public issue for a vulnerability. See [SECURITY.md](SECURITY.md).

## License

By contributing you agree that your contribution is licensed under the MIT License of this project.
