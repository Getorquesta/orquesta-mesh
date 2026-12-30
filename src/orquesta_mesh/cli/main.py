"""orquesta-mesh: the command line."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

import click
from rich.console import Console
from rich.markdown import Markdown
from rich.markup import escape
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.tree import Tree

from .. import __version__, context, policy
from ..client import Client, HubError, apply_result, work_once
from ..context import ApplyConflict, ContextError, State
from ..engines import EngineError
from ..local import MeshDenied
from ..model import MeshConfigError, load_project

ACCENT = "#22c55e"
console = Console()
TEMPLATES = Path(__file__).parent / "templates"


def panel(body, title: str, color: str = ACCENT) -> None:
    console.print(Panel(body, title=f"[bold {color}]{title}[/]", border_style=color, padding=(1, 2)))


def fail(msg: str, hint: str | None = None) -> None:
    panel(f"[red]{escape(str(msg))}[/]" + (f"\n\n[dim]{hint}[/]" if hint else ""), "✖ Error", "red")
    sys.exit(1)


def project(path: str):
    try:
        return load_project(path)
    except MeshConfigError as e:
        fail(str(e))


def hub_url() -> str:
    return os.environ.get("MESH_HUB", "http://127.0.0.1:8790")


def token_for(subject: str, root: Path, explicit: str | None) -> str:
    if explicit:
        return explicit
    if os.environ.get("MESH_TOKEN"):
        return os.environ["MESH_TOKEN"]
    f = root / ".mesh" / "tokens.json"
    if f.exists():
        t = json.loads(f.read_text(encoding="utf-8")).get(subject)
        if t:
            return t
    fail(f"no token for {subject!r}", "set MESH_TOKEN, or run the hub in this folder so .mesh/tokens.json exists")
    raise SystemExit  # unreachable


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="orquesta-mesh")
def cli() -> None:
    """Coordinate coding agents from different programs: who may ask whom,
    and the state and code diffs that travel between them."""


# --------------------------------------------------------------------------- create
@cli.group()
def create() -> None:
    """Scaffold a new project."""


@create.command("mesh")
@click.argument("name")
def create_mesh(name: str) -> None:
    """Create a mesh folder with two example agents."""
    slug = name.strip().lower().replace(" ", "-").replace("_", "-")
    dest = Path.cwd() / slug
    if dest.exists():
        fail(f"{dest} already exists")
    src = TEMPLATES / "mesh"
    for f in src.rglob("*"):
        if f.is_dir():
            continue
        rel = f.relative_to(src)
        out = dest / (".gitignore" if rel.name == "gitignore" else rel)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(f.read_text(encoding="utf-8").replace("{{name}}", slug), encoding="utf-8")
    tree = Tree(f"[bold]{slug}/[/]")
    tree.add("mesh.jsonc        [dim]who may ask whom[/]")
    ag = tree.add("agents/")
    ag.add("architect.jsonc  [dim]claude[/]")
    ag.add("builder.jsonc    [dim]codex[/]")
    tree.add("README.md")
    panel(tree, "✨ Mesh created")
    console.print(f"  cd {slug} && orquesta-mesh check\n")


# --------------------------------------------------------------------------- check / graph
@cli.command()
@click.option("--path", default=".", help="Mesh folder.")
def check(path: str) -> None:
    """Validate mesh.jsonc and agents/, and show the graph."""
    mesh = project(path)
    missing = []
    for a in mesh.agents:
        exe = {"claude": "claude", "codex": "codex", "gemini": "gemini", "kiro": "kiro-cli"}.get(a.engine)
        if exe and not shutil.which(exe):
            missing.append(f"{a.name}: `{exe}` not on PATH")
        workdir = mesh.workdir(a.name)
        if not workdir.exists():
            missing.append(f"{a.name}: workdir {workdir} does not exist")
        elif not context.is_repo(workdir):
            # What runtime.execute does with no repository to open a worktree in.
            effect = ("every request will be refused" if a.engine == "command"
                      else "encargos will be refused and consultas answered in place")
            missing.append(f"{a.name}: workdir {workdir} is not in a git repository: {effect}")
    _graph(mesh)
    if missing:
        panel("\n".join(f"[yellow]•[/] {escape(m)}" for m in missing), "⚠ Warnings", "yellow")
    else:
        console.print(f"[green]✓[/] {len(mesh.agents)} agents, {len(mesh.edges)} edges, digest [dim]{mesh.digest()}[/]")


@cli.command()
@click.option("--path", default=".", help="Mesh folder.")
@click.option("--format", "output_format", type=click.Choice(["tree", "mermaid"]), default="tree", show_default=True)
def graph(path: str, output_format: str) -> None:
    """Show agents and edges."""
    mesh = project(path)
    if output_format == "mermaid":
        _mermaid(mesh)
    else:
        _graph(mesh)


def _mermaid(mesh) -> None:
    # Keep agent names (including Mermaid keywords like "end") in labels only.
    ids = {agent.name: f"n{i}" for i, agent in enumerate(mesh.agents)}
    click.echo("flowchart LR")
    for agent in mesh.agents:
        click.echo(f'    {ids[agent.name]}["{agent.name} ({agent.engine})"]')
    for edge in mesh.edges:
        label = edge.kind
        if edge.approval != "none":
            label += f" approval={edge.approval}"
        click.echo(f'    {ids[edge.frm]} -->|"{label}"| {ids[edge.to]}')


def _graph(mesh) -> None:
    tree = Tree(f"[bold {ACCENT}]{mesh.name}[/]  [dim]enforce={mesh.enforce}[/]")
    for a in mesh.agents:
        node = tree.add(f"[bold]{a.name}[/] [dim]({a.engine})[/]  {a.description}")
        for e in mesh.edges:
            if e.frm != a.name:
                continue
            color = "cyan" if e.kind == "consulta" else "magenta"
            extra = []
            if e.approval != "none":
                extra.append(f"approval={e.approval}")
            if e.capabilities:
                extra.append("caps=" + ",".join(e.capabilities))
            if e.per_hour:
                extra.append(f"{e.per_hour}/h")
            node.add(f"[{color}]{e.kind}[/] → [bold]{e.to}[/] [dim]{' '.join(extra)}[/]")
    panel(tree, "🕸  Mesh")


# --------------------------------------------------------------------------- kickoff (local)
def _state_opts(f):
    f = click.option("--summary", default="", help="State: where you are, in a sentence or two.")(f)
    f = click.option("--decision", "decisions", multiple=True, help="State: a decision the other agent must keep (repeatable).")(f)
    return f


@cli.command()
@click.option("--from", "frm", required=True, help="Requesting agent.")
@click.option("--to", "to", required=True, help="Target agent.")
@click.option("--encargo", is_flag=True, help="A work order (default: a consulta, read-only).")
@click.option("--capability", default=None)
@click.option("--share-diff", is_flag=True, help="Send your uncommitted changes as a git diff.")
@click.option("--apply/--no-apply", "do_apply", default=None, help="Apply the returned diff to your working tree.")
@click.option("--yes", is_flag=True, help="Approve without asking (you are the owner).")
@click.option("--path", default=".", help="Mesh folder.")
@_state_opts
@click.argument("content")
def kickoff(frm, to, encargo, capability, share_diff, do_apply, yes, path, summary, decisions, content) -> None:
    """Run one request on this machine, no hub."""
    mesh = project(path)
    kind = "encargo" if encargo else "consulta"
    started = time.time()
    panel(f"[bold]{frm}[/] → [bold]{to}[/]  [dim]{kind}[/]\n\n{escape(content)}", "🚀 Request")
    _share_tip(mesh.workdir(frm), share_diff)

    def approve(req, decision) -> bool:
        body = f"[bold]{req.frm}[/] wants [bold]{req.to}[/] to run an [magenta]{req.kind}[/]."
        if req.bundle.diff:
            body += f"\nIt carries {req.bundle.stat()}."
        panel(body, "✋ Approval needed", "yellow")
        if yes:
            return True
        if not sys.stdin.isatty():
            console.print("  [dim]no terminal to ask in: not approved (pass --yes to approve)[/]")
            return False
        return click.confirm("Approve?", default=False)

    try:
        from ..local import run_local

        bundle_state = State(summary=summary, decisions=list(decisions))
        res = run_local(mesh, frm=frm, to=to, content=content, kind=kind, capability=capability,
                        share_diff=share_diff, approve=approve,
                        progress=lambda m: console.print(f"  [dim]›[/] {escape(m)}"),
                        state=bundle_state)
    except MeshDenied as e:
        fail(f"denied: {e.reason}", _deny_hint(e.reason))
    except (ContextError, EngineError) as e:
        fail(str(e))
    _show_result(res.output, res.bundle.diff, res.branch, time.time() - started)
    if res.bundle.diff.strip():
        if do_apply is None:
            if sys.stdin.isatty():
                do_apply = click.confirm(f"Apply the diff to {mesh.workdir(frm)}?", default=False)
            else:
                do_apply = False
                console.print(f"  [dim]not applied (pass --apply); it is also on branch {res.branch}[/]")
        if do_apply:
            files = context.apply(mesh.workdir(frm), res.bundle.diff)
            console.print(f"[green]✓[/] applied to {len(files)} file(s)")


def _deny_hint(reason: str) -> str:
    return {
        "no_edge": "No edge grants this. Add one to mesh.jsonc.",
        "capability": "The edge exists but not for this capability.",
        "rate_limited": "The edge's per_hour limit is used up.",
        "not_approved": "The owner did not approve it.",
        "unknown_agent": "Check the agent names with `orquesta-mesh graph`.",
        "share_diff_disabled": "This edge has share_diff: false.",
        "unauthorized": "The token is wrong or was revoked: check MESH_TOKEN, or ask the owner for rotate-token.",
        "not_in_mesh": "This agent is not in the live mesh any more.",
    }.get(reason, "")


def _dur(secs: float) -> str:
    secs = max(0, int(round(secs)))
    return f"{secs // 60}m {secs % 60:02d}s" if secs >= 60 else f"{secs}s"


def _took(r: dict, started: float) -> float:
    """Time from sending to finishing, as the hub saw it (approval wait included)."""
    try:
        return float(r["updated_at"]) - float(r["created_at"])
    except (KeyError, TypeError, ValueError):
        return time.time() - started


def _printable(text: str) -> str:
    # Lines of a non-UTF-8 file arrive as surrogate escapes; show them as U+FFFD.
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def _show_result(output: str, diff: str, branch: str | None, secs: float) -> None:
    body = Markdown(output) if output.strip() else "[dim](no text)[/]"
    panel(body, f"✅ Result  [dim]{_dur(secs)}[/]", "green")
    if diff.strip():
        files = context.diff_files(diff)
        head = escape(f"{len(files)} file(s): " + ", ".join(files[:12])) + (f"  [dim]branch {branch}[/]" if branch else "")
        console.print(Panel(Syntax(_printable(diff[:12000]), "diff", theme="ansi_dark", word_wrap=True),
                            title=f"[bold green]📦 Diff[/]  [dim]{head}[/]", border_style="green"))


# --------------------------------------------------------------------------- hub
@cli.command()
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8790, show_default=True, type=int)
@click.option("--path", default=".", help="Folder that holds .mesh/ (hub state).")
def hub(host, port, path) -> None:
    """Run the hub: holds the live mesh, routes requests, keeps the audit log."""
    from ..hub import open_hub, serve

    root = Path(path).resolve()
    _, first = open_hub(root)
    httpd, _ = serve(root, host, port)
    body = f"listening on [bold]http://{host}:{port}[/]\nstate in {root / '.mesh'}"
    if first:
        body += "\n\nOwner token written to .mesh/tokens.json (0600). The live mesh is empty:\nrun `orquesta-mesh plan` and `orquesta-mesh apply`."
    if host not in ("127.0.0.1", "localhost", "::1"):
        body += "\n\n[yellow]Listening beyond localhost: put TLS in front of it.[/]"
    panel(body, f"🕸  orquesta-mesh hub {__version__}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        console.print("\nbye")


def _owner(path: str, token: str | None) -> Client:
    return Client(hub_url(), token_for("owner", Path(path).resolve(), token))


@cli.command()
@click.option("--path", default=".")
@click.option("--token", default=None, help="Owner token (default: MESH_TOKEN or .mesh/tokens.json).")
def plan(path, token) -> None:
    """Show what `apply` would change on the hub."""
    mesh = project(path)
    try:
        _, out = _owner(path, token).call("POST", "/v1/mesh/plan", {"mesh": mesh.to_dict()})
    except HubError as e:
        fail(str(e))
    _print_plan(out)
    Path(path, ".mesh").mkdir(exist_ok=True)
    Path(path, ".mesh", "last-plan").write_text(out["plan_id"], encoding="utf-8")


def _print_plan(out: dict) -> None:
    if out["empty"]:
        panel("[green]No changes.[/] The hub already runs this mesh.", "📋 Plan")
        return
    lines = []
    for c in out["changes"]:
        color = {"+": "green", "-": "red", "~": "yellow"}[c[0]]
        risky = "  [bold red]⚠ risky[/]" if c in out["risky"] else ""
        lines.append(f"[{color}]{escape(c)}[/]{risky}")
    lines.append(f"\n[dim]plan {out['plan_id']}  {out['base'][:8]} → {out['target'][:8]}[/]")
    panel("\n".join(lines), "📋 Plan")


@cli.command()
@click.option("--path", default=".")
@click.option("--token", default=None)
@click.option("--plan-id", default=None, help="Default: the last `plan` run here.")
@click.option("--yes", is_flag=True, help="Confirm risky changes (unattended encargo, enforce not on).")
def apply(path, token, plan_id, yes) -> None:
    """Apply the last plan to the hub."""
    pid = plan_id or (Path(path, ".mesh", "last-plan").read_text(encoding="utf-8").strip() if Path(path, ".mesh", "last-plan").exists() else None)
    if not pid:
        fail("no plan", "run `orquesta-mesh plan` first")
    c = _owner(path, token)
    try:
        _, out = c.call("POST", "/v1/mesh/apply", {"plan_id": pid, "confirm": yes})
    except HubError as e:
        if e.status == 412:
            panel(escape("\n".join(e.body.get("risky", []))), "⚠ Risky changes", "yellow")
            if click.confirm("Apply anyway?", default=False):
                _, out = c.call("POST", "/v1/mesh/apply", {"plan_id": pid, "confirm": True})
            else:
                sys.exit(1)
        else:
            fail(str(e), "plan again" if e.status == 409 else None)
    msg = f"[green]✓[/] applied plan {out['applied']}  digest {out['digest'][:8]}"
    if out.get("new_agent_tokens"):
        msg += "\nnew agent tokens in .mesh/tokens.json: " + ", ".join(out["new_agent_tokens"])
    panel(msg, "🕸  Applied", "green")


# --------------------------------------------------------------------------- ask / serve
@cli.command()
@click.argument("to")
@click.argument("content")
@click.option("--as", "as_agent", required=True, help="Your agent name.")
@click.option("--encargo", is_flag=True)
@click.option("--capability", default=None)
@click.option("--share-diff", is_flag=True, help="Send your uncommitted changes as a git diff.")
@click.option("--apply/--no-apply", "do_apply", default=False, help="Apply the returned diff here.")
@click.option("--no-wait", is_flag=True, help="Print the request id and return.")
@click.option("--path", default=".", help="Mesh folder (to find your workdir and token).")
@click.option("--token", default=None)
@_state_opts
def ask(to, content, as_agent, encargo, capability, share_diff, do_apply, no_wait, path, token, summary, decisions) -> None:
    """Send a request through the hub and wait for the result."""
    mesh = project(path)
    c = Client(hub_url(), token_for(as_agent, Path(path).resolve(), token))
    workdir = mesh.workdir(as_agent)
    state = State(summary=summary, decisions=list(decisions))
    bundle = None
    try:
        if share_diff:
            bundle = context.capture(workdir, state=state, origin=as_agent)
        elif not state.empty():
            bundle = context.Bundle(state=state, origin=as_agent)
        out = c.ask(to, content, "encargo" if encargo else "consulta", capability, bundle)
    except ContextError as e:
        fail(str(e))
    except HubError as e:
        fail(f"denied: {e.body.get('error')}", _deny_hint(e.body.get("error", "")))
    rid = out["id"]
    panel(f"[bold]{as_agent}[/] → [bold]{to}[/]  [dim]{'encargo' if encargo else 'consulta'}  {rid}[/]\n\n{escape(content)}"
          + (f"\n\n[dim]carries {bundle.stat()}[/]" if bundle and bundle.diff else ""), "🚀 Request sent")
    _share_tip(workdir, share_diff)
    if no_wait:
        if out.get("status") == "pending_approval":
            console.print(f"  [yellow]✋ waiting for approval[/] [dim](owner: orquesta-mesh approve {rid})[/]")
        console.print(f"  [dim]follow it with[/] orquesta-mesh result {rid} --as {as_agent}")
        return
    started = time.time()

    shown = {"n": 0, "pending": False}

    def show(r: dict) -> None:
        if r["status"] == "pending_approval" and not shown["pending"]:
            shown["pending"] = True
            console.print(f"  [yellow]✋ waiting for approval[/] [dim](orquesta-mesh approve {rid})[/]")
        notes = r.get("progress") or []
        for p in notes[shown["n"]:]:
            console.print(f"  [dim]›[/] {escape(str(p['note']))}")
        shown["n"] = len(notes)

    r = c.wait(rid, on_change=show)
    if r["status"] != "completed":
        fail(f"{r['status']}: {r.get('error') or r.get('reason') or ''}")
    res = r["result"] or {}
    diff = ((res.get("bundle") or {}).get("diff")) or ""
    _show_result(res.get("output", ""), diff, res.get("branch"), _took(r, started))
    if diff.strip() and do_apply:
        files = apply_result(workdir, res)
        console.print(f"[green]✓[/] applied to {len(files)} file(s) in {workdir}")
    elif diff.strip():
        console.print(f"  [dim]not applied: orquesta-mesh result {rid} --as {as_agent} --apply[/]")


def _share_tip(workdir: Path, share_diff: bool) -> None:
    """Point out work the other side can't see when it isn't being sent."""
    if share_diff or not context.is_repo(workdir):
        return
    try:
        base = context.shared_base(workdir)
        n = len(context.diff_files(context.capture(workdir, base=base).diff)) if base else 0
    except ContextError:
        return
    if n:
        console.print(f"  [dim]tip: {n} file(s) of your work aren't committed and pushed; the other side won't see them "
                      "(--share-diff sends them)[/]")


@cli.command()
@click.argument("agent")
@click.option("--path", default=".")
@click.option("--token", default=None)
@click.option("--once", is_flag=True, help="Handle one request and exit.")
def serve(agent, path, token, once) -> None:
    """Work as AGENT: take requests from the hub, run them, send results back."""
    mesh = project(path)
    try:
        a = mesh.agent(agent)
    except KeyError:
        fail(f"no agent {agent!r} in this mesh")
    c = Client(hub_url(), token_for(agent, Path(path).resolve(), token))
    panel(f"[bold]{agent}[/] ({a.engine}) in {mesh.workdir(agent)}\nhub {hub_url()}", "🤖 Agent online")
    log = lambda m: console.print(f"[dim]{time.strftime('%H:%M:%S')}[/] {escape(str(m))}")
    while True:
        try:
            rid = work_once(c, a, mesh.workdir(agent), wait=20, log=log)
        except HubError as e:
            if e.status in (401, 403):
                fail(str(e), _hub_hint(e.status))
            log(f"hub said {e}; retrying")
            time.sleep(5)
            continue
        except OSError as e:
            log(f"hub unreachable: {e}; retrying")
            time.sleep(5)
            continue
        except KeyboardInterrupt:
            return
        if once and rid:
            return


@cli.command()
@click.argument("request_id")
@click.option("--as", "as_agent", required=True, help="Your agent name (the requester).")
@click.option("--apply/--no-apply", "do_apply", default=False, help="Apply the returned diff here.")
@click.option("--path", default=".")
@click.option("--token", default=None)
def result(request_id, as_agent, do_apply, path, token) -> None:
    """Wait for a request sent with --no-wait and show (or apply) its result."""
    mesh = project(path)
    c = Client(hub_url(), token_for(as_agent, Path(path).resolve(), token))
    started = time.time()
    try:
        r = c.wait(request_id)
    except HubError as e:
        fail(str(e))
    if r["status"] != "completed":
        fail(f"{r['status']}: {r.get('error') or r.get('reason') or ''}")
    res = r["result"] or {}
    diff = ((res.get("bundle") or {}).get("diff")) or ""
    _show_result(res.get("output", ""), diff, res.get("branch"), _took(r, started))
    if diff.strip() and do_apply:
        files = apply_result(mesh.workdir(as_agent), res)
        console.print(f"[green]✓[/] applied to {len(files)} file(s) in {mesh.workdir(as_agent)}")


# --------------------------------------------------------------------------- owner tools
@cli.command()
@click.option("--path", default=".")
@click.option("--token", default=None, help="Owner token (default: MESH_TOKEN or .mesh/tokens.json).")
@click.option("--no-browser", is_flag=True, help="Print the sign-in link instead of opening it.")
def ui(path, token, no_browser) -> None:
    """Open the web console, signed in as the owner.

    The link carries a one-time code that works once, for 60 seconds; the
    console trades it for a 12-hour session the hub keeps only in memory.
    """
    import webbrowser

    try:
        _, out = _owner(path, token).call("POST", "/v1/ui/code", {})
    except HubError as e:
        fail(str(e))
    url = f"{hub_url().rstrip('/')}/ui/#code={out['code']}"
    if no_browser or not webbrowser.open(url):
        panel(f"Open this within 60 s (it works once):\n[bold]{url}[/]", "🖥  Console")
    else:
        panel(f"Opened the console at [bold]{hub_url().rstrip('/')}/ui/[/]", "🖥  Console")


@cli.command("rotate-token")
@click.argument("subject")
@click.option("--path", default=".", help="The hub's folder (holds .mesh/hub.db).")
def rotate_token(subject, path) -> None:
    """Replace the token of SUBJECT (an agent, or `owner`). Run where the hub runs."""
    from ..hub import open_hub

    hub_obj, _ = open_hub(Path(path).resolve())
    known = {a.name for a in hub_obj.store.live_mesh().agents} | {"owner"}
    if subject not in known:
        fail(f"{subject!r} is not an agent of the live mesh")
    hub_obj._save_tokens({subject: hub_obj.store.issue(subject)})
    hub_obj.store.audit("owner", "token.rotated", subject=subject)
    hub_obj.store.db.commit()
    console.print(f"[green]✓[/] new token for {subject} in .mesh/tokens.json; the old one no longer works")

@cli.command()
@click.argument("request_id")
@click.option("--path", default=".")
@click.option("--token", default=None)
@click.option("--note", default="")
def approve(request_id, path, token, note) -> None:
    """Approve a pending encargo."""
    _decide(request_id, path, token, note, True)


@cli.command()
@click.argument("request_id")
@click.option("--path", default=".")
@click.option("--token", default=None)
@click.option("--note", default="")
def deny(request_id, path, token, note) -> None:
    """Reject a pending encargo."""
    _decide(request_id, path, token, note, False)


def _decide(rid, path, token, note, ok) -> None:
    c = _owner(path, token)
    try:
        r = c.get(rid)
        if ok and (r.get("bundle") or {}).get("diff"):
            files = context.diff_files(r["bundle"]["diff"])
            console.print(f"[dim]carries a diff touching {len(files)} file(s): {', '.join(files[:10])}[/]")
        _, out = c.call("POST", f"/v1/requests/{rid}/{'approve' if ok else 'deny'}", {"note": note})
    except HubError as e:
        fail(str(e))
    console.print(f"[green]✓[/] {rid} → {out['status']}")


@cli.command()
@click.option("--path", default=".")
@click.option("--token", default=None)
@click.option("--status", default=None)
@click.option("--json", "json_output", is_flag=True, help="Print the requests as JSON instead of a table.")
def requests(path, token, status, json_output) -> None:
    """List requests on the hub."""
    _, out = _owner(path, token).call("GET", "/v1/requests" + (f"?status={status}" if status else ""))
    if json_output:
        click.echo(json.dumps(out["requests"], indent=2))
        return
    t = Table(border_style=ACCENT)
    for col in ("id", "from", "to", "kind", "status", "reason"):
        t.add_column(col)
    for r in out["requests"]:
        t.add_row(r["id"], r["from"], r["to"], r["kind"], r["status"], r.get("reason") or "")
    console.print(t)


@cli.command()
@click.option("--path", default=".")
@click.option("--token", default=None)
@click.option("--limit", default=30)
@click.option("--json", "json_output", is_flag=True, help="Print the audit entries as JSON instead of a table.")
def audit(path, token, limit, json_output) -> None:
    """Show the hub's audit log."""
    _, out = _owner(path, token).call("GET", f"/v1/audit?limit={limit}")
    if json_output:
        click.echo(json.dumps(out["audit"], indent=2))
        return
    t = Table(border_style=ACCENT)
    for col in ("at", "actor", "action", "detail"):
        t.add_column(col)
    for a in out["audit"]:
        t.add_row(time.strftime("%m-%d %H:%M:%S", time.localtime(a["at"])), a["actor"], a["action"],
                  json.dumps(a["detail"])[:90])
    console.print(t)


@cli.command()
@click.option("--path", default=".")
@click.option("--as", "as_agent", required=True)
@click.option("--json", "json_output", is_flag=True, help="Print the directory as JSON instead of a table.")
def directory(path, as_agent, json_output) -> None:
    """What AGENT may ask, per target (from the local mesh file)."""
    mesh = project(path)
    entries = policy.directory(mesh, as_agent)
    if json_output:
        click.echo(json.dumps(entries, indent=2))
        return
    t = Table(border_style=ACCENT)
    for col in ("agent", "engine", "offers", "you may send"):
        t.add_column(col)
    for p in entries:
        routes = ", ".join(f"{r['kind']}" + (f" ({r['approval']} approves)" if r["approval"] != "none" else "")
                           for r in p["allowed"]) or "[dim]nothing[/]"
        t.add_row(p["name"], p["engine"], ", ".join(p["offers"]), routes)
    console.print(t)


def main() -> None:
    try:
        cli(standalone_mode=False)
    except click.exceptions.Abort:
        console.print("[dim]aborted[/]")
        sys.exit(130)
    except click.ClickException as e:
        e.show()
        sys.exit(e.exit_code)
    except ApplyConflict as e:
        fail(str(e), "the other files were applied; fix the markers, then git add them")
    except ContextError as e:
        fail(str(e))
    except HubError as e:
        fail(str(e), _hub_hint(e.status))
    except OSError as e:  # connection refused, DNS, timeouts
        fail(f"cannot reach the hub at {hub_url()}: {getattr(e, 'reason', e)}",
             "start it with: orquesta-mesh hub (or set MESH_HUB)")


def _hub_hint(status: int) -> str | None:
    return {401: "the token is wrong or was revoked (rotate-token, or check MESH_TOKEN)",
            403: "the hub refused it: check the mesh with orquesta-mesh graph",
            409: "it changed meanwhile: look again and retry"}.get(status)


if __name__ == "__main__":
    main()
