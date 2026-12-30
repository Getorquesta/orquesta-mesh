// Orquesta Mesh console. Plain DOM, no build step, no third-party code.
// Everything that comes from the hub is inserted as text (never as HTML),
// and the session token lives in sessionStorage only.
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const SVGNS = "http://www.w3.org/2000/svg";
const ORG_COLORS = ["#22c55e", "#38bdf8", "#a78bfa", "#f59e0b", "#fb7185", "#22d3ee", "#f472b6", "#a3e635"];
const NODE_PALETTE = [
  { fill: "#0f2a22", stroke: "#34d399", text: "#6ee7b7" },
  { fill: "#0f2233", stroke: "#38bdf8", text: "#7dd3fc" },
  { fill: "#241a33", stroke: "#a78bfa", text: "#c4b5fd" },
  { fill: "#2f230d", stroke: "#f59e0b", text: "#fcd34d" },
  { fill: "#2f1420", stroke: "#fb7185", text: "#fda4af" },
  { fill: "#0f2b2d", stroke: "#22d3ee", text: "#67e8f9" },
];
const STATUS = ["pending_approval", "queued", "running", "completed", "failed", "denied", "cancelled"];
const LABEL = { pending_approval: "pending", queued: "queued", running: "running", completed: "completed", failed: "failed", denied: "denied", cancelled: "cancelled" };

/* ---------- tiny DOM helpers ---------- */
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "style") Object.assign(el.style, v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : String(kid));
  return el;
}
function put(el, ...kids) {
  el.replaceChildren(...kids.flat(2).filter((k) => k != null && k !== false));
  return el;
}
function s(tag, attrs, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null) el.append(kid.nodeType ? kid : String(kid));
  return el;
}
function icon(path) {
  const svg = s("svg", { viewBox: "0 0 24 24" });
  for (const d of [].concat(path)) svg.append(s("path", { d }));
  return svg;
}
const I = {
  arrow: "M5 12h14M13 6l6 6-6 6",
  search: ["M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14z", "m20 20-4-4"],
  plus: "M12 5v14M5 12h14",
  check: "m5 12 5 5 9-10",
  x: "M6 6l12 12M18 6 6 18",
  edit: ["M4 20h4L19 9l-4-4L4 16z", "m13.5 6.5 4 4"],
  trash: ["M4 7h16", "M9 7V4h6v3", "M6 7l1 13h10l1-13"],
};
function initials(name) {
  const parts = String(name).split(/[-_\s.]+/).filter(Boolean);
  const i = parts.length > 1 ? parts[0][0] + parts[1][0] : String(name).slice(0, 2);
  return i.toUpperCase();
}
function ago(t) {
  if (!t) return "never";
  const d = Math.max(0, Date.now() / 1000 - t);
  if (d < 45) return "just now";
  if (d < 3600) return Math.round(d / 60) + "m ago";
  if (d < 86400) return Math.round(d / 3600) + "h ago";
  return Math.round(d / 86400) + "d ago";
}
function when(t) { return t ? new Date(t * 1000).toLocaleString() : ""; }
function hash(str) { let x = 0; for (const c of str) x = (x * 31 + c.charCodeAt(0)) >>> 0; return x; }
function pill(status) { return h("span", { class: "pill " + status }, LABEL[status] || status); }
function toast(msg, bad) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (bad ? " bad" : "");
  t.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => (t.hidden = true), 3200);
}

/* ---------- API ---------- */
const KEY = "omesh.console";
let token = sessionStorage.getItem(KEY);

async function api(method, path, body) {
  const res = await fetch("/v1/" + path, {
    method,
    headers: { Authorization: "Bearer " + token, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  if (res.status === 401) { signedOut("Your session ended. Run orquesta-mesh ui again."); throw new Error("unauthorized"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.message || data.error || res.statusText);
    err.data = data;
    throw err;
  }
  return data;
}

async function signIn() {
  const m = location.hash.match(/code=([A-Za-z0-9_-]+)/);
  if (m) {
    history.replaceState(null, "", location.pathname); // the code never stays in the address bar
    try {
      const res = await fetch("/ui/session", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code: m[1] }) });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "expired");
      token = data.token;
      sessionStorage.setItem(KEY, token);
    } catch {
      return signedOut("That code was used already or expired. Run orquesta-mesh ui again.");
    }
  }
  if (!token) return signedOut("");
  $("#signin").hidden = true;
  $("#app").hidden = false;
  if (!location.hash) location.hash = "#/mesh";
  start();
}

function signedOut(msg) {
  token = null;
  sessionStorage.removeItem(KEY);
  stop();
  $("#app").hidden = true;
  $("#signin").hidden = false;
  $("#signin-msg").textContent = msg || "";
}

$("#signout").addEventListener("click", async () => {
  try { await api("POST", "ui/signout"); } catch {}
  signedOut("Signed out.");
});

/* ---------- state + polling ---------- */
const st = { mesh: null, reqs: [], presence: {}, orgs: [], audit: [], filter: "", status: "", onlineOnly: false, orgFilter: "", pos: {}, lit: null };
let timers = [];

function start() {
  stop();
  const fast = async () => {
    try {
      const [r, p] = await Promise.all([api("GET", "requests"), api("GET", "presence")]);
      st.reqs = r.requests || [];
      st.presence = p.agents || {};
      render(false);
    } catch {}
  };
  const slow = async () => {
    try {
      const [m, o] = await Promise.all([api("GET", "mesh"), api("GET", "orgs")]);
      const changed = !st.mesh || st.mesh.digest !== m.digest || JSON.stringify(st.orgs) !== JSON.stringify(o.orgs);
      st.mesh = m;
      st.orgs = o.orgs || [];
      if (changed) render(true);
    } catch {}
  };
  slow().then(fast);
  timers = [setInterval(fast, 2000), setInterval(slow, 10000)];
}
function stop() { timers.forEach(clearInterval); timers = []; }
async function refresh() {
  const [m, o, r, p] = await Promise.all([api("GET", "mesh"), api("GET", "orgs"), api("GET", "requests"), api("GET", "presence")]);
  Object.assign(st, { mesh: m, orgs: o.orgs || [], reqs: r.requests || [], presence: p.agents || {} });
  render(true);
}

/* ---------- derived ---------- */
const orgOf = (agent) => st.orgs.find((o) => o.agents.includes(agent));
const online = (agent) => !!(st.presence[agent] && st.presence[agent].online);
function colourFor(agent) {
  const o = orgOf(agent);
  if (o) return { fill: o.color + "22", stroke: o.color, text: o.color };
  return NODE_PALETTE[hash(agent) % NODE_PALETTE.length];
}
function counts() {
  const c = Object.fromEntries(STATUS.map((k) => [k, 0]));
  for (const r of st.reqs) c[r.status] = (c[r.status] || 0) + 1;
  return c;
}

/* ---------- chrome ---------- */
function route() { return (location.hash.replace(/^#\//, "") || "mesh").split("/"); }
window.addEventListener("hashchange", () => render(true));

function renderChrome() {
  const [view] = route();
  document.querySelectorAll(".side nav a").forEach((a) => a.classList.toggle("on", a.dataset.view === view));
  const c = counts();
  const agents = (st.mesh && st.mesh.agents) || [];
  const on = agents.filter((a) => online(a.name)).length;
  $("#nav-pending").textContent = c.pending_approval || "";
  $("#nav-orgs").textContent = st.orgs.length || "";
  $("#foot-online").textContent = `${on} agent${on === 1 ? "" : "s"} online`;
  $(".side-foot .dot").classList.toggle("off", on === 0);
  const titles = { mesh: ["Coordination", (st.mesh && st.mesh.name) || "Agent Mesh"], requests: ["Coordination", "Requests"],
    audit: ["Coordination", "Audit log"], orgs: ["Workspace", "Organizations"] };
  const [eb, ti] = titles[view] || titles.mesh;
  $("#eyebrow").textContent = eb;
  $("#title").textContent = ti;
  const stat = (n, label, cls) => h("span", { class: cls || "" }, h("b", null, n), label);
  put($("#stats"), 
    stat(agents.length, "agents"), stat(on, "online", "ok"), stat(((st.mesh && st.mesh.edges) || []).length, "links"),
    stat(c.running + c.queued, "in flight"), stat(c.pending_approval, "pending", c.pending_approval ? "warn" : ""),
    stat(c.completed, "completed"), stat(c.failed, "failed", c.failed ? "bad" : ""),
    c.cancelled ? stat(c.cancelled, "cancelled") : null,
  );
}

function render(full) {
  if (!st.mesh) return;
  renderChrome();
  const [view, id] = route();
  if (view === "mesh") return full || !$(".mesh") ? viewMesh() : updateMesh();
  if (view === "requests") return viewRequests(full);
  if (view === "orgs") return full ? viewOrgs() : null;
  if (view === "audit") return full ? viewAudit() : null;
  if (view === "r" && id && full) { viewRequests(true); openRequest(id); }
}

/* ---------- mesh view ---------- */
function approver(e) {
  const a = e.approval || (e.kind === "encargo" ? "owner" : "none");
  return a === "none" ? "auto" : a + " approves";
}
function askCommand(e) {
  const work = e.kind === "encargo";
  return `orquesta-mesh ask ${e.to} \\\n  "${work ? "Add /health" : "Where is auth?"}" \\\n  --as ${e.from}${work ? " --encargo" : ""}`;
}
function viewMesh() {
  const edges = st.mesh.edges || [];
  const agents = st.mesh.agents || [];
  const links = h("div", { class: "col" },
    h("div", { class: "col-h" }, "Links", h("span", null, String(edges.length))),
    edges.length ? edges.map((e, i) => h("div", { class: "link", "data-edge": i,
      onmouseenter: () => { st.lit = i; updateMesh(); }, onmouseleave: () => { st.lit = null; updateMesh(); } },
      h("div", { class: "ends" }, e.from, icon(I.arrow), e.to),
      h("div", { class: "meta" }, [e.kind, approver(e),
        e.per_hour ? e.per_hour + "/h" : null, e.capabilities ? e.capabilities.join(", ") : null].filter(Boolean).join(" · ")),
    )) : h("div", { class: "empty" }, "No links yet."),
    h("div", { class: "col-h" }, "From an agent"),
    h("div", { class: "code-box" }, edges[0]
      ? askCommand(edges[0])
      : "# in the hub's folder\norquesta-mesh plan\norquesta-mesh apply"),
  );

  const orgChips = st.orgs.filter((o) => o.agents.length).map((o) =>
    h("button", { class: "chip" + (st.orgFilter === o.id ? " on" : ""), onclick: () => { st.orgFilter = st.orgFilter === o.id ? "" : o.id; viewMesh(); } },
      h("span", { class: "sw", style: { background: o.color } }), o.name));
  const stage = h("div", { class: "stage", id: "stage" },
    h("div", { class: "stage-tools" },
      h("button", { class: "chip" + (st.onlineOnly ? " on" : ""), onclick: () => { st.onlineOnly = !st.onlineOnly; viewMesh(); } }, "Online only"),
      orgChips),
    agents.length ? null : h("div", { class: "empty" }, h("h3", null, "The mesh is empty"), "Declare agents in mesh.jsonc, then:", h("pre", { class: "cmd" }, "orquesta-mesh plan && orquesta-mesh apply")),
    h("div", { class: "legend" }, h("span", null, h("i"), "encargo"), h("span", null, h("i", { class: "dash" }), "consulta"), h("span", null, h("i", { class: "live" }), "live request")),
  );
  const activity = h("div", { class: "col", id: "activity" });
  put($("#view"), h("div", { class: "mesh" }, links, stage, activity));
  drawGraph();
  renderActivity();
}

function visibleAgents() {
  return (st.mesh.agents || []).filter((a) => (!st.onlineOnly || online(a.name)) && (!st.orgFilter || (orgOf(a.name) || {}).id === st.orgFilter));
}

function layout(agents, W, H) {
  // Each organization gets its own region, left to right; agents sit on a small
  // ring inside it. Agents keep their spot once dragged.
  const groups = {};
  for (const a of agents) (groups[(orgOf(a.name) || {}).name || "~"] ||= []).push(a.name);
  const order = Object.keys(groups).sort();
  const regionW = W / order.length;
  order.forEach((g, gi) => {
    const list = groups[g];
    const cx = regionW * (gi + 0.5), cy = H / 2 - 4;
    const r = list.length === 1 ? 0 : Math.max(80, Math.min(regionW * 0.32, H * 0.3, 60 + list.length * 22));
    list.forEach((name, i) => {
      if (st.pos[name]) return;
      const t = -Math.PI / 2 + (2 * Math.PI * i) / list.length + (list.length === 2 ? 0 : 0);
      st.pos[name] = { x: cx + r * Math.cos(t), y: cy + r * Math.sin(t) };
    });
  });
}

function edgePath(a, b, bend) {
  const dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy) || 1;
  const ux = dx / len, uy = dy / len, R = 38;
  const sx = a.x + ux * R, sy = a.y + uy * R, ex = b.x - ux * (R + 6), ey = b.y - uy * (R + 6);
  const mx = (sx + ex) / 2 - uy * bend, my = (sy + ey) / 2 + ux * bend;
  return `M${sx.toFixed(1)} ${sy.toFixed(1)} Q${mx.toFixed(1)} ${my.toFixed(1)} ${ex.toFixed(1)} ${ey.toFixed(1)}`;
}

function drawGraph() {
  const stage = $("#stage");
  if (!stage) return;
  const W = stage.clientWidth || 800, H = stage.clientHeight || 600;
  const agents = visibleAgents();
  const names = new Set(agents.map((a) => a.name));
  layout(agents, W, H);
  const svg = s("svg", { class: "graph", viewBox: `0 0 ${W} ${H}` });
  svg.append(s("defs", null,
    s("marker", { id: "arr", viewBox: "0 0 10 10", refX: "8", refY: "5", markerWidth: "7", markerHeight: "7", orient: "auto-start-reverse" }, s("path", { d: "M0 0 L10 5 L0 10 z", fill: "#55606f", stroke: "none" })),
    s("marker", { id: "arr-lit", viewBox: "0 0 10 10", refX: "8", refY: "5", markerWidth: "7", markerHeight: "7", orient: "auto-start-reverse" }, s("path", { d: "M0 0 L10 5 L0 10 z", fill: "#7dd3fc", stroke: "none" })),
    s("filter", { id: "glow", x: "-50%", y: "-50%", width: "200%", height: "200%" }, s("feGaussianBlur", { stdDeviation: "2.2" }), s("feMerge", null, s("feMergeNode"), s("feMergeNode", { in: "SourceGraphic" }))),
  ));
  // organization halos
  const gOrgs = s("g");
  for (const o of st.orgs) {
    const pts = o.agents.filter((n) => names.has(n)).map((n) => st.pos[n]);
    if (!pts.length) continue;
    const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y), pad = 70;
    const x0 = Math.min(...xs) - pad, y0 = Math.min(...ys) - pad, x1 = Math.max(...xs) + pad, y1 = Math.max(...ys) + pad + 26;
    gOrgs.append(s("rect", { class: "org-ring", x: x0, y: y0, width: x1 - x0, height: y1 - y0, rx: 26, fill: o.color, stroke: o.color }));
    gOrgs.append(s("text", { class: "org-label", x: x0 + 14, y: y0 + 18, fill: o.color }, o.name));
  }
  svg.append(gOrgs);
  const gEdges = s("g", { id: "g-edges" });
  const gNodes = s("g", { id: "g-nodes" });
  svg.append(gEdges, gNodes);
  (st.mesh.edges || []).forEach((e, i) => {
    if (!names.has(e.from) || !names.has(e.to)) return;
    const twin = (st.mesh.edges || []).some((f) => f.from === e.to && f.to === e.from);
    const d = edgePath(st.pos[e.from], st.pos[e.to], twin ? 28 : 18);
    gEdges.append(s("g", { "data-edge": i },
      s("path", { d, class: "edge " + e.kind, "marker-end": "url(#arr)" }),
      s("path", { d, class: "flow", hidden: "" }),
    ));
  });
  for (const a of agents) {
    const p = st.pos[a.name];
    const g = s("g", { class: "node", transform: `translate(${p.x} ${p.y})`, "data-agent": a.name });
    g.append(
      s("rect", { class: "halo", x: -42, y: -42, width: 84, height: 84, rx: 24, opacity: "0.1" }),
      s("rect", { class: "tile", x: -34, y: -34, width: 68, height: 68, rx: 18, "stroke-width": 2 }),
      s("rect", { x: -32, y: -32, width: 64, height: 32, rx: 16, fill: "#fff", opacity: "0.035", stroke: "none" }),
      s("text", { class: "ini", "text-anchor": "middle", "dominant-baseline": "central", "font-size": 21, "font-weight": 700 }, initials(a.name)),
      s("circle", { class: "on", cx: 27, cy: -27, r: 6.5, stroke: "#0b0c0f", "stroke-width": 3 }),
      s("text", { y: 54, "text-anchor": "middle", "font-size": 14, "font-weight": 600, fill: "#e4e7ec", stroke: "#0b0c0f", "stroke-width": 5, "paint-order": "stroke" }, a.name),
      s("text", { class: "sub", y: 71, "text-anchor": "middle", "font-size": 10.5, fill: "#6b7280", stroke: "#0b0c0f", "stroke-width": 4, "paint-order": "stroke", "font-family": "ui-monospace, monospace" }),
    );
    drag(g, a.name);
    gNodes.append(g);
  }
  stage.querySelector("svg.graph")?.remove();
  stage.prepend(svg);
  updateMesh();
}

function drag(g, name) {
  let start = null, moved = false;
  g.addEventListener("pointerdown", (ev) => {
    start = { x: ev.clientX, y: ev.clientY, p: { ...st.pos[name] } };
    moved = false;
    g.setPointerCapture(ev.pointerId);
  });
  g.addEventListener("pointermove", (ev) => {
    if (!start) return;
    const svg = g.ownerSVGElement, k = svg.viewBox.baseVal.width / svg.clientWidth;
    const dx = (ev.clientX - start.x) * k, dy = (ev.clientY - start.y) * k;
    if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
    st.pos[name] = { x: start.p.x + dx, y: start.p.y + dy };
    g.setAttribute("transform", `translate(${st.pos[name].x} ${st.pos[name].y})`);
    (st.mesh.edges || []).forEach((e, i) => {
      if (e.from !== name && e.to !== name) return;
      const el = svg.querySelector(`#g-edges [data-edge="${i}"]`);
      if (!el) return;
      const twin = st.mesh.edges.some((f) => f.from === e.to && f.to === e.from);
      const d = edgePath(st.pos[e.from], st.pos[e.to], twin ? 28 : 18);
      el.querySelectorAll("path").forEach((p) => p.setAttribute("d", d));
    });
  });
  g.addEventListener("pointerup", () => {
    start = null;
    if (!moved) { location.hash = "#/requests"; st.filter = name; }
  });
}

function updateMesh() {
  const svg = $("svg.graph");
  if (!svg) return;
  const live = {};
  for (const r of st.reqs) {
    if (["running", "queued", "pending_approval"].includes(r.status)) {
      const k = r.from + ">" + r.to;
      live[k] = live[k] === "running" || r.status === "running" ? "running" : r.status === "queued" ? "queued" : live[k] || "pending";
    }
  }
  (st.mesh.edges || []).forEach((e, i) => {
    const g = svg.querySelector(`#g-edges [data-edge="${i}"]`);
    if (!g) return;
    const [edge, flow] = g.querySelectorAll("path");
    const state = live[e.from + ">" + e.to];
    const lit = st.lit === i || !!state;
    edge.classList.toggle("lit", lit);
    edge.setAttribute("marker-end", lit ? "url(#arr-lit)" : "url(#arr)");
    flow.toggleAttribute("hidden", !state);
    flow.classList.toggle("pending", state === "pending");
  });
  svg.querySelectorAll(".node").forEach((g) => {
    const name = g.dataset.agent;
    const a = st.mesh.agents.find((x) => x.name === name) || {};
    const on = online(name), col = colourFor(name);
    const busy = st.reqs.some((r) => r.to === name && r.status === "running");
    g.querySelector(".tile").setAttribute("fill", on ? col.fill : "#16191f");
    g.querySelector(".tile").setAttribute("stroke", on ? col.stroke : "#363c47");
    g.querySelector(".halo").setAttribute("fill", col.stroke);
    g.querySelector(".halo").style.display = busy ? "" : "none";
    g.querySelector(".ini").setAttribute("fill", on ? col.text : "#8a92a0");
    g.querySelector(".on").setAttribute("fill", on ? "#22c55e" : "#4b5361");
    const org = orgOf(name);
    g.querySelector(".sub").textContent = [a.engine || "claude", busy ? "working" : on ? "online" : "offline", org ? org.name : null].filter(Boolean).join(" · ");
  });
  renderActivity();
}

function renderActivity() {
  const box = $("#activity");
  if (!box) return;
  const items = st.reqs.slice(0, 40);
  put(box, 
    h("div", { class: "col-h big" }, "Activity", h("span", { class: "pill" }, `${items.length} recent`)),
    items.length ? items.map(actItem) : h("div", { class: "empty" }, h("h3", null, "No requests yet"), "Agents ask each other with", h("pre", { class: "cmd" }, "orquesta-mesh ask <agent> \"…\" --as <you>")),
  );
}

function actItem(r) {
  const pending = r.status === "pending_approval";
  return h("div", { class: "act" + (pending ? " pending" : ""), onclick: () => openRequest(r.id) },
    h("div", { class: "row" }, h("b", null, r.from), icon(I.arrow), h("b", null, r.to), h("span", { class: "ago" }, "· " + ago(r.created_at)), pill(r.status)),
    h("div", { class: "txt" }, r.content),
    pending ? h("div", { class: "actions" },
      h("button", { class: "btn primary sm", onclick: (ev) => { ev.stopPropagation(); decide(r.id, true); } }, icon(I.check), "Approve"),
      h("button", { class: "btn sm", onclick: (ev) => { ev.stopPropagation(); decide(r.id, false); } }, "Deny")) : null,
  );
}

async function decide(id, approve) {
  try {
    await api("POST", `requests/${id}/${approve ? "approve" : "deny"}`, { note: approve ? "approved in the console" : "denied in the console" });
    toast(approve ? "Approved. The agent picks it up on its next pull." : "Denied.");
    await refresh();
    if (!$("#drawer").hidden) openRequest(id);
  } catch (e) { toast(e.message, true); }
}

/* ---------- requests view ---------- */
function viewRequests(full) {
  if (full || !$("#req-table")) {
    const seg = h("div", { class: "seg" }, ["", ...STATUS].map((k) =>
      h("button", { class: st.status === k ? "on" : "", onclick: () => { st.status = k; viewRequests(true); } }, k ? LABEL[k] : "all")));
    const input = h("input", { placeholder: "Search agent, capability or text…", value: st.filter, oninput: (ev) => { st.filter = ev.target.value; fillRequests(); } });
    put($("#view"), h("div", { class: "page" },
      h("div", { class: "toolbar" }, h("label", { class: "search" }, icon(I.search), input), seg),
      h("div", { class: "card" }, h("table", null,
        h("thead", null, h("tr", null, ["Request", "From → to", "Kind", "Status", "Created"].map((t) => h("th", null, t)))),
        h("tbody", { id: "req-table" }))),
    ));
  }
  fillRequests();
}

function fillRequests() {
  const q = st.filter.trim().toLowerCase();
  const rows = st.reqs.filter((r) => (!st.status || r.status === st.status) &&
    (!q || [r.from, r.to, r.capability, r.content, r.id].some((v) => String(v || "").toLowerCase().includes(q))));
  const body = $("#req-table");
  if (!body) return;
  put(body, ...(rows.length ? rows.map((r) => h("tr", { class: "click", onclick: () => openRequest(r.id) },
    h("td", { class: "clip" }, r.content, h("div", { class: "sub" }, r.id)),
    h("td", null, r.from, " → ", r.to),
    h("td", null, h("span", { class: "pill kind-" + r.kind }, r.kind), r.capability ? h("div", { class: "sub" }, r.capability) : null),
    h("td", null, pill(r.status)),
    h("td", null, ago(r.created_at)),
  )) : [h("tr", null, h("td", { colspan: 5 }, h("div", { class: "empty" }, "Nothing matches.")))]));
}

/* ---------- request drawer ---------- */
function closeDrawer() { $("#drawer").hidden = true; $("#drawer-back").hidden = true; }
$("#drawer-back").addEventListener("click", closeDrawer);
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") closeDrawer(); });

function diffView(text) {
  const box = h("div", { class: "diff" });
  for (const line of String(text).split("\n").slice(0, 4000)) {
    const cls = line.startsWith("diff --git") ? "file" : line.startsWith("@@") ? "hunk"
      : line.startsWith("+") && !line.startsWith("+++") ? "add" : line.startsWith("-") && !line.startsWith("---") ? "del" : "";
    box.append(h("div", { class: cls }, line || " "));
  }
  return box;
}

function bundleView(b, title) {
  if (!b) return null;
  const stt = b.state || {};
  const out = [h("div", { class: "sec-h" }, title)];
  const kv = h("dl", { class: "kv" });
  if (stt.summary) kv.append(h("dt", null, "summary"), h("dd", null, stt.summary));
  if (b.base) kv.append(h("dt", null, "base"), h("dd", { class: "mono" }, b.base.slice(0, 12)));
  if (stt.files && stt.files.length) kv.append(h("dt", null, "files"), h("dd", { class: "mono" }, stt.files.join("\n")));
  out.push(kv);
  if (stt.decisions && stt.decisions.length) out.push(h("div", { class: "sec-h" }, "Decisions"), h("ul", { class: "plain" }, stt.decisions.map((d) => h("li", null, d))));
  if (stt.open_questions && stt.open_questions.length) out.push(h("div", { class: "sec-h" }, "Open questions"), h("ul", { class: "plain" }, stt.open_questions.map((d) => h("li", null, d))));
  if (b.diff) out.push(h("div", { class: "sec-h" }, `Diff · ${(b.diff.length / 1024).toFixed(1)} KB`), diffView(b.diff));
  return h("div", { class: "sec" }, out);
}

async function openRequest(id) {
  let r;
  try { r = await api("GET", "requests/" + id); } catch (e) { return toast(e.message, true); }
  const res = r.result || {};
  const kv = h("dl", { class: "kv" },
    h("dt", null, "kind"), h("dd", null, h("span", { class: "pill kind-" + r.kind }, r.kind)),
    r.capability ? [h("dt", null, "capability"), h("dd", null, r.capability)] : null,
    h("dt", null, "approval"), h("dd", null, r.approval || "none"),
    r.reason ? [h("dt", null, "reason"), h("dd", null, r.reason)] : null,
    h("dt", null, "created"), h("dd", null, when(r.created_at)),
    h("dt", null, "updated"), h("dd", null, when(r.updated_at)),
    res.branch ? [h("dt", null, "branch"), h("dd", { class: "mono" }, res.branch)] : null,
  );
  const progress = (r.progress || []).length ? h("div", { class: "sec" }, h("div", { class: "sec-h" }, "Progress"),
    h("ul", { class: "timeline" }, r.progress.map((p) => h("li", null, h("span", { class: "t" }, ago(p.at)), p.note)))) : null;
  const actions = [];
  if (r.status === "pending_approval") actions.push(
    h("button", { class: "btn", onclick: () => decide(r.id, false) }, "Deny"),
    h("button", { class: "btn primary", onclick: () => decide(r.id, true) }, icon(I.check), "Approve"));
  if (["pending_approval", "queued"].includes(r.status)) actions.unshift(h("button", { class: "btn danger", onclick: async () => {
    try { await api("POST", `requests/${r.id}/cancel`); toast("Cancelled."); await refresh(); openRequest(r.id); } catch (e) { toast(e.message, true); }
  } }, "Cancel"));
  const d = $("#drawer");
  put(d, 
    h("div", { class: "drawer-h" },
      h("div", null, h("div", { class: "eyebrow" }, r.id), h("div", { class: "title" }, `${r.from} → ${r.to}`)),
      pill(r.status),
      h("button", { class: "ghost x", onclick: closeDrawer, title: "Close" }, "Esc")),
    h("div", { class: "drawer-b" },
      h("div", { class: "sec-h" }, "Request"), h("div", { class: "box" }, r.content),
      h("div", { class: "sec" }, kv),
      progress,
      r.error ? h("div", { class: "sec" }, h("div", { class: "sec-h" }, "Error"), h("div", { class: "box" }, r.error)) : null,
      res.output ? h("div", { class: "sec" }, h("div", { class: "sec-h" }, "Answer"), h("div", { class: "box" }, res.output)) : null,
      bundleView(res.bundle, "What came back"),
      bundleView(r.bundle, "Context sent with the request"),
    ),
    actions.length ? h("div", { class: "drawer-f" }, actions) : null,
  );
  d.hidden = false;
  $("#drawer-back").hidden = false;
}

/* ---------- organizations ---------- */
function viewOrgs() {
  const agents = (st.mesh.agents || []).map((a) => a.name);
  const loose = agents.filter((n) => !orgOf(n));
  const card = (o) => h("div", { class: "card org" },
    h("div", { class: "org-h" },
      h("div", { class: "org-badge", style: { background: o.color } }, initials(o.name)),
      h("div", null, h("h3", null, o.name), h("div", { class: "sub" }, `${o.id} · ${o.agents.length} agent${o.agents.length === 1 ? "" : "s"}`))),
    h("p", null, o.description || ""),
    h("div", { class: "agents" }, o.agents.length ? o.agents.map(tag) : h("span", { class: "muted" }, "No agents yet.")),
    h("div", { class: "org-foot" },
      h("button", { class: "btn sm", onclick: () => orgForm(o) }, icon(I.edit), "Edit"),
      h("button", { class: "btn sm danger", onclick: () => orgDelete(o) }, icon(I.trash), "Delete")),
  );
  put($("#view"), h("div", { class: "page" },
    h("p", { class: "note" }, "Organizations group agents in the console and on the graph. They do not grant anything: who may ask whom is still decided only by ", h("code", null, "mesh.jsonc"), " through plan and apply."),
    h("div", { class: "orgs" },
      st.orgs.map(card),
      h("button", { class: "card org new", onclick: () => orgForm(null) }, h("div", null, icon(I.plus), h("div", null, "New organization"))),
    ),
    loose.length ? h("div", { class: "sec" }, h("div", { class: "sec-h" }, "Not in an organization"), h("div", { class: "agents" }, loose.map(tag))) : null,
  ));
}

function tag(name) {
  const c = colourFor(name);
  return h("span", { class: "agent-tag" },
    h("span", { class: "ini", style: { background: c.fill, color: c.text } }, initials(name)), name,
    h("span", { class: "dot" + (online(name) ? "" : " off") }));
}

function orgForm(o) {
  const agents = (st.mesh.agents || []).map((a) => a.name);
  let color = (o && o.color) || ORG_COLORS[st.orgs.length % ORG_COLORS.length];
  const name = h("input", { type: "text", maxlength: 60, value: o ? o.name : "", placeholder: "Platform team" });
  const desc = h("textarea", { rows: 3, maxlength: 280, placeholder: "What these agents look after" });
  desc.value = o ? o.description : "";
  const sw = h("div", { class: "swatches" });
  const paint = () => put(sw, ...ORG_COLORS.map((c) => h("button", { type: "button", class: c === color ? "on" : "", title: c,
    style: { background: c }, onclick: () => { color = c; paint(); } })));
  paint();
  const pick = h("div", { class: "pick" }, agents.map((n) => {
    const other = orgOf(n);
    return h("label", null, h("input", { type: "checkbox", value: n, checked: o ? o.agents.includes(n) : false }), n,
      other && (!o || other.id !== o.id) ? h("span", { class: "other" }, "in " + other.name) : null);
  }));
  const err = h("div", { class: "err" });
  const save = async () => {
    const body = { name: name.value.trim(), description: desc.value.trim(), color,
      agents: [...pick.querySelectorAll("input:checked")].map((i) => i.value) };
    try {
      if (o) await api("POST", "orgs/" + o.id, body);
      else await api("POST", "orgs", body);
      closeDrawer();
      toast(o ? "Organization saved." : "Organization created.");
      await refresh();
    } catch (e) { err.textContent = e.data && e.data.error === "org_exists" ? "An organization with that name exists." : e.message; }
  };
  const d = $("#drawer");
  put(d, 
    h("div", { class: "drawer-h" }, h("div", null, h("div", { class: "eyebrow" }, "Workspace"), h("div", { class: "title" }, o ? "Edit organization" : "New organization")),
      h("button", { class: "ghost x", onclick: closeDrawer }, "Esc")),
    h("div", { class: "drawer-b" }, h("div", { class: "form" },
      h("label", null, "Name", name),
      h("label", null, "Description", desc),
      h("label", null, "Colour", sw),
      h("div", null, h("div", { class: "sec-h" }, "Agents"), h("p", { class: "note" }, "An agent belongs to one organization; ticking it here moves it."), pick),
      err)),
    h("div", { class: "drawer-f" }, h("button", { class: "btn", onclick: closeDrawer }, "Cancel"), h("button", { class: "btn primary", onclick: save }, o ? "Save" : "Create")),
  );
  d.hidden = false;
  $("#drawer-back").hidden = false;
  name.focus();
}

function orgDelete(o) {
  const d = $("#drawer");
  put(d, 
    h("div", { class: "drawer-h" }, h("div", null, h("div", { class: "eyebrow" }, "Workspace"), h("div", { class: "title" }, "Delete " + o.name + "?")),
      h("button", { class: "ghost x", onclick: closeDrawer }, "Esc")),
    h("div", { class: "drawer-b" }, h("p", null, `Its ${o.agents.length} agent(s) stay in the mesh with every link they have; they just stop being grouped.`)),
    h("div", { class: "drawer-f" }, h("button", { class: "btn", onclick: closeDrawer }, "Keep it"),
      h("button", { class: "btn danger", onclick: async () => {
        try { await api("POST", `orgs/${o.id}/delete`); closeDrawer(); toast("Organization deleted."); await refresh(); } catch (e) { toast(e.message, true); }
      } }, icon(I.trash), "Delete")),
  );
  d.hidden = false;
  $("#drawer-back").hidden = false;
}

/* ---------- audit ---------- */
async function viewAudit() {
  let rows = [];
  try { rows = (await api("GET", "audit?limit=200")).audit || []; } catch (e) { return toast(e.message, true); }
  const detail = (d) => Object.entries(d || {}).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join("  ");
  put($("#view"), h("div", { class: "page" }, h("div", { class: "card" }, h("table", null,
    h("thead", null, h("tr", null, ["When", "Actor", "Action", "Detail"].map((t) => h("th", null, t)))),
    h("tbody", null, rows.length ? rows.map((a) => h("tr", null,
      h("td", null, ago(a.at), h("div", { class: "sub" }, when(a.at))),
      h("td", null, a.actor),
      h("td", null, h("span", { class: "pill" + (/denied|failed/.test(a.action) ? " failed" : /completed|approved|applied/.test(a.action) ? " completed" : "") }, a.action)),
      h("td", { class: "clip mono" }, detail(a.detail)),
    )) : h("tr", null, h("td", { colspan: 4 }, h("div", { class: "empty" }, "Nothing audited yet.")))),
  ))));
}

window.addEventListener("resize", () => { if (route()[0] === "mesh") { st.pos = {}; drawGraph(); } });
signIn();
