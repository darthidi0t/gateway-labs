/* Gateway Labs - frontend (vanilla JS, no build step) */
"use strict";

const STAGES = [
  ["auth", "AUTH", "⌁"], ["identity", "AGENT ID", "◉"], ["access", "ACCESS", "⊘"], ["routing", "ROUTER", "⟁"],
  ["model_access", "MODEL ACL", "▣"], ["limits", "LIMITS", "▤"], ["quotas", "QUOTAS", "⬡"], ["tools_request", "TOOLS ▲", "⚙"],
  ["guardian", "GUARDIAN", "⛨"], ["compaction", "COMPACT", "⧉"], ["upstream", "UPSTREAM", "⇄"], ["tools_response", "TOOLS ▼", "⚙"],
  ["deps", "DEPS", "⬢"], ["hallucination", "HALLUC", "◎"], ["accounting", "METER", "∑"],
];
const LIST_STAGES = [["auth", "AUTH", "⌁"], ["identity", "AGENT ID", "◉"], ["visibility", "VISIBILITY", "◐"]];
const STAGE_NAMES = Object.fromEntries([...STAGES, ...LIST_STAGES].map(s => [s[0], s[1]]));
const NODE_GLYPH = { alpha_primary: "α", beta_primary: "β", gamma_local: "γ" };

const S = {
  labs: [], tools: {}, status: null, settings: null, config: null, view: "home", labId: null,
  results: {}, passMap: JSON.parse(localStorage.getItem("gl.pass") || "{}"), sel: {}, traffic: [], stats: {},
  suite: null, running: new Set(), pg: null, seenTraffic: new Set(),
};

/* ------------------------------------------------------------ utilities */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const fmt = n => (n ?? 0).toLocaleString();

function jsonHtml(obj) {
  const s = typeof obj === "string" ? obj : JSON.stringify(obj, null, 2);
  return esc(s).replace(/(&quot;(?:\\.|[^&]|&(?!quot;))*?&quot;)(\s*:)?|\b(true|false)\b|\bnull\b|-?\b\d+(?:\.\d+)?(?:e[+-]?\d+)?\b/g, (m, str, colon, bool) => {
    if (str) return colon ? `<span class="j-key">${str}</span>${colon}` : `<span class="j-str">${str}</span>`;
    if (bool) return `<span class="j-bool">${m}</span>`;
    if (m === "null") return `<span class="j-null">${m}</span>`;
    return `<span class="j-num">${m}</span>`;
  });
}

function toast(msg, kind = "") {
  const t = document.createElement("div");
  t.className = "toast " + kind;
  t.innerHTML = msg;
  $("#toasts").appendChild(t);
  setTimeout(() => { t.style.opacity = "0"; t.style.transition = "opacity .4s"; }, 3800);
  setTimeout(() => t.remove(), 4300);
}

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  const code = localStorage.getItem("gl.access");
  if (code) headers["X-Lab-Access"] = code;
  const res = await fetch(path, { ...opts, headers, body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body });
  if (res.status === 401 && path.startsWith("/api/") && path !== "/api/auth") { showGate(); throw new Error("access code required"); }
  let data = null;
  try { data = await res.json(); } catch { data = null; }
  if (!res.ok && !opts.allowError) { const e = new Error((data && (data.error?.message || data.error)) || res.statusText); e.data = data; e.status = res.status; throw e; }
  return data;
}

function savePass() { localStorage.setItem("gl.pass", JSON.stringify(S.passMap)); }
function labById(id) { return S.labs.find(l => l.id === id); }
function accentOf(lab) { return lab?.accent || "#00f0ff"; }

/* ------------------------------------------------------------ access gate */
function showGate() {
  if ($(".gate")) return;
  const g = document.createElement("div");
  g.className = "gate";
  g.innerHTML = `<div class="panel box corner"><div class="kicker">RESTRICTED UPLINK</div>
    <h1 class="title" style="font-size:22px">Access code</h1><p class="lead" style="font-size:12.5px">This lab is exposed through a public tunnel. Enter the <span class="mono">LAB_ACCESS_CODE</span> from your <span class="mono">.env</span>.</p>
    <input id="gateCode" type="password" placeholder="••••••••" autofocus /><button class="btn primary" style="width:100%;justify-content:center" id="gateBtn">Authenticate</button></div>`;
  document.body.appendChild(g);
  const go = async () => {
    const code = $("#gateCode").value.trim();
    const r = await fetch("/api/auth", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }) }).then(r => r.json());
    if (r.ok) { localStorage.setItem("gl.access", code); g.remove(); boot(); } else toast("Access denied", "bad");
  };
  $("#gateBtn").onclick = go;
  $("#gateCode").onkeydown = e => e.key === "Enter" && go();
}

/* ------------------------------------------------------------ boot */
async function boot() {
  try {
    const auth = await fetch("/api/auth").then(r => r.json());
    if (auth.required && !localStorage.getItem("gl.access")) return showGate();
    const [labs, settings, config] = await Promise.all([api("/api/labs"), api("/api/settings"), api("/api/config")]);
    S.labs = labs.labs; S.tools = labs.tools; S.settings = settings; S.config = config;
  } catch (e) {
    if (!$(".gate")) $("#main").innerHTML = `<div class="empty"><div class="radar"></div><div class="big">WAITING FOR AGENT UPLINK…</div><p>${esc(e.message)}</p></div>`;
    setTimeout(boot, 3000);
    return;
  }
  renderTarget();
  renderSidebar();
  route();
  refreshStatus();
  setInterval(refreshStatus, 8000);
  setInterval(pollTraffic, 2500);
}

window.addEventListener("hashchange", route);
function route() {
  const h = location.hash.replace(/^#\/?/, "");
  const [view, id] = h.split("/");
  S.view = view || "home";
  S.labId = id || null;
  renderSidebar();
  const main = $("#main");
  main.scrollTop = 0;
  const views = { home: viewHome, lab: viewLab, playground: viewPlayground, suite: viewSuite, uplink: viewUplink };
  (views[S.view] || viewHome)(main);
}
const go = (h) => { location.hash = "#/" + h; };

/* ------------------------------------------------------------ chrome */
const isConnected = () => !!S.settings?.quilr_api_key_set;
function quilrHost() { try { return new URL(S.settings?.quilr_base_url || "").host; } catch { return S.settings?.quilr_base_url || ""; } }
function renderTarget() {
  const chip = $("#targetChip");
  if (!chip) return;
  const probe = S.status?.quilr?.probe;
  chip.classList.remove("ok", "warn");
  if (!isConnected()) { $("span", chip).textContent = "QUILR AI · NOT CONNECTED"; return; }
  chip.classList.add(probe ? (probe.ok ? "ok" : "warn") : "warn");
  $("span", chip).textContent = `QUILR AI · ${quilrHost()}` + (probe && !probe.ok ? " · CHECK KEY" : "");
}
$("#runAllBtn").onclick = () => {
  if (!isConnected()) { toast("Connect your Quilr AI tenant first", "bad"); go("uplink"); return; }
  go("suite"); setTimeout(() => runSuite(), 50);
};

function renderSidebar() {
  const sb = $("#sidebar");
  const item = (hash, ic, lbl, sub, accent, extra = "") => {
    const active = ("#/" + hash) === (location.hash || "#/home") || (hash === "home" && !location.hash);
    return `<div class="nav-item ${active ? "active" : ""}" style="--item-accent:${accent}" onclick="location.hash='#/${hash}'">
      <div class="ic">${ic}</div><div class="lbl">${lbl}${sub ? `<small>${sub}</small>` : ""}</div>${extra}</div>`;
  };
  let html = `<div class="nav-sec">COMMAND</div>` + item("home", "⌬", "Mission Control", "OVERVIEW", "#00f0ff");
  html += `<div class="nav-sec">LABS</div>`;
  for (const lab of S.labs) {
    const total = lab.scenarios.length;
    const passed = lab.scenarios.filter(s => S.passMap[s.id] === true).length;
    const cls = passed === total ? "all" : passed ? "some" : "";
    html += item("lab/" + lab.id, lab.icon, lab.title, lab.code, lab.accent, `<span class="score ${cls}">${passed}/${total}</span>`);
  }
  html += `<div class="nav-sec">TOOLS</div>` + item("playground", "✦", "Playground", "FREE-FORM REQUESTS", "#ff3d8b") +
    item("suite", "▶", "Test Suite", "ALL MISSIONS", "#00ff9d") + item("uplink", "☁", "Quilr Connect", "TENANT · PROVIDERS · TUNNELS", "#ffb020");
  sb.innerHTML = html;
}

async function refreshStatus() {
  try { S.status = await api("/api/status"); } catch { return; }
  const sv = S.status.services || {};
  const dot = (k, lbl) => `<span class="sdot ${sv[k]?.ok ? "ok" : "bad"}" title="${k}"><i></i>${lbl}</span>`;
  const tn = Object.values(S.status.tunnels || {}).filter(Boolean).length;
  const tt = Object.keys(S.status.tunnels || {}).length;
  $("#statusDots").innerHTML = dot("model-alpha", "α") + dot("model-beta", "β") + dot("model-gamma", "γ") +
    `<span class="sdot ${tn === tt ? "ok" : "bad"}" title="cloudflare tunnels"><i></i>☁ ${tn}/${tt}</span>`;
  renderTarget();
  if (S.view === "uplink") renderTunnels();
  if (S.view === "home" && !$("#packets")?.childElementCount) drawTopology();
}

/* ============================================================ HOME */
function viewHome(main) {
  const total = S.labs.reduce((a, l) => a + l.scenarios.length, 0);
  const passed = Object.values(S.passMap).filter(v => v === true).length;
  main.innerHTML = `<div class="view">
    <div class="kicker">MISSION CONTROL</div>
    <h1 class="title">LLM Gateway Test Range</h1>
    <p class="lead">A range for exercising <b>your Quilr AI LLM Gateway</b>: topic &amp; alias routing, tool control, token limits, per-agent caps, conversation compaction,
    hallucination detection, the Guardian agent and model visibility. The test-runner <b>agent</b> sends requests to Quilr AI, and Quilr AI calls three lab <b>model</b> nodes in Docker through Cloudflare tunnels.
    The model nodes record what Quilr AI forwarded to them, so you can see compaction, Guardian instructions and retries from the provider side.</p>
    ${isConnected() ? "" : `<div class="variant-box" style="margin-top:14px">Not connected yet. Open <a href="#/uplink" style="color:#ffb020">Quilr Connect</a>, register the lab model tunnels as providers in Quilr AI, create the two lab apps and paste the app keys.</div>`}
    <div class="kpis">
      <div class="panel kpi"><div class="k">Requests</div><div class="v" id="kReq">–</div><div class="s" id="kReqS"></div></div>
      <div class="panel kpi"><div class="k">Blocked</div><div class="v" id="kBlk" style="color:var(--red)">–</div><div class="s" id="kBlkS"></div></div>
      <div class="panel kpi"><div class="k">Tokens</div><div class="v" id="kTok">–</div><div class="s">in / out</div></div>
      <div class="panel kpi"><div class="k">Avg latency</div><div class="v" id="kSp">–</div><div class="s">via Quilr AI</div></div>
      <div class="panel kpi"><div class="k">Missions passed</div><div class="v" style="color:var(--green)">${passed}<span class="dim" style="font-size:15px">/${total}</span></div><div class="s">against ${esc(quilrHost() || "Quilr AI")}</div></div>
    </div>
    <div class="hero">
      <div class="panel pad corner"><div class="panel-title">Live topology</div><div class="topology" id="topo"></div></div>
      <div class="panel pad"><div class="panel-title">Traffic feed <span class="chip info" style="margin-left:auto">agent → Quilr AI</span></div><div class="feed" id="feed"><div class="empty" style="padding:30px"><div class="big">NO TRAFFIC YET</div></div></div></div>
    </div>
    <div class="panel-title" style="margin-top:26px">Labs</div>
    <div class="lab-grid">${S.labs.map(lab => {
      const t = lab.scenarios.length, p = lab.scenarios.filter(s => S.passMap[s.id] === true).length;
      return `<div class="panel lab-card" style="--card-accent:${lab.accent}" onclick="location.hash='#/lab/${lab.id}'">
        <div class="row" style="justify-content:space-between"><span class="ic">${lab.icon}</span><span class="code">${lab.code}</span></div>
        <h3>${esc(lab.title)}</h3><p>${esc(lab.tagline)}</p>
        <div class="row" style="justify-content:space-between;margin-bottom:8px"><span class="dim mono" style="font-size:11px">${t} missions</span><span class="mono" style="font-size:11px;color:${lab.accent}">${p}/${t}</span></div>
        <div class="progress"><i style="width:${t ? (100 * p / t) : 0}%"></i></div></div>`;
    }).join("")}</div>
  </div>`;
  drawTopology();
  S.seenTraffic = new Set();
  pollTraffic(true);
}

function providerList() { return (S.config?.providers || []); }

function drawTopology() {
  const el = $("#topo");
  if (!el) return;
  const provs = providerList().slice(0, 3);
  const tun = S.status?.tunnels || {};
  const ys = [60, 165, 270];
  const nodeTun = p => tun[p.node];
  const tunBadge = (url, x, y) => `<text x="${x}" y="${y}" class="sub" fill="${url ? "#00ff9d" : "#56607e"}" style="font-family:var(--mono);font-size:9px">☁ ${url ? "tunnel up" : "no tunnel"}</text>`;
  el.innerHTML = `<svg viewBox="0 0 720 330" preserveAspectRatio="xMidYMid meet">
    <defs><filter id="glow"><feGaussianBlur stdDeviation="3" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
    <linearGradient id="gwg" x1="0" x2="1"><stop offset="0" stop-color="#00f0ff" stop-opacity=".18"/><stop offset="1" stop-color="#7c5cff" stop-opacity=".18"/></linearGradient></defs>
    <path id="p-a" class="topo-link" d="M150,165 L290,165"/>
    ${provs.map((p, i) => `<path id="p-m${i}" class="topo-link" d="M450,165 C520,165 520,${ys[i]} 575,${ys[i]}"/>`).join("")}
    <g class="topo-node"><rect x="20" y="125" width="130" height="80" rx="14"/><text x="85" y="160" text-anchor="middle">AGENT</text><text x="85" y="178" text-anchor="middle" class="sub">test-runner</text>${tunBadge(tun.agent, 46, 222)}</g>
    <g class="topo-node"><rect x="290" y="95" width="160" height="140" rx="16" style="fill:url(#gwg);stroke:#00f0ff"/><text x="370" y="150" text-anchor="middle" style="font-size:13px">GATEWAY</text>
      <text x="370" y="170" text-anchor="middle" class="sub">Quilr AI LLM Gateway</text>
      <text x="370" y="188" text-anchor="middle" class="sub">${esc(quilrHost())}</text>
      <text x="330" y="252" class="sub" fill="${S.status?.quilr?.probe?.ok ? "#00ff9d" : "#ff4d6d"}" style="font-family:var(--mono);font-size:9px">◉ ${S.status?.quilr?.probe?.ok ? "connected" : (isConnected() ? "unreachable / bad key" : "not connected")}</text></g>
    ${provs.map((p, i) => `<g class="topo-node" id="tn-${i}"><rect x="575" y="${ys[i] - 36}" width="135" height="72" rx="12"/>
      <text x="590" y="${ys[i] - 14}" style="font-size:11px">${NODE_GLYPH[p.label] || "•"} ${esc(p.label)}</text>
      <text x="590" y="${ys[i] + 2}" class="sub">${esc(p.models.slice(0, 2).join(", "))}</text>
      ${tunBadge(nodeTun(p), 590, ys[i] + 22)}</g>`).join("")}
    <g id="packets"></g></svg>`;
}

function firePacket(item) {
  const g = $("#packets");
  if (!g) return;
  const color = item.status === 200 ? "#00ff9d" : (item.status >= 500 || !item.status) ? "#ff4d6d" : "#ffb020";
  const provs = providerList();
  const idx = provs.findIndex(p => p.models.includes(item.served_model));
  const mk = (pathId, delay, dur) => {
    const c = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    c.setAttribute("r", "5"); c.setAttribute("fill", color); c.setAttribute("filter", "url(#glow)"); c.setAttribute("opacity", "0");
    c.innerHTML = `<animateMotion dur="${dur}s" begin="${delay}s" fill="freeze"><mpath href="#${pathId}"/></animateMotion>
      <animate attributeName="opacity" values="0;1;1;0" dur="${dur}s" begin="${delay}s" fill="freeze"/>`;
    g.appendChild(c);
    setTimeout(() => c.remove(), (delay + dur) * 1000 + 200);
  };
  mk("p-a", 0, 0.6);
  if (idx >= 0 && idx < 3) mk("p-m" + idx, 0.6, 0.7);
}

async function pollTraffic(force) {
  if (S.view !== "home") return;
  let items = [], stats = {};
  try { [items, stats] = await Promise.all([api("/api/traffic"), api("/api/stats")]); } catch { return; }
  const feed = $("#feed");
  if (!feed) return;
  const fresh = items.filter(i => !S.seenTraffic.has(i.id));
  if (!force) fresh.slice(0, 6).reverse().forEach((it, i) => setTimeout(() => firePacket(it), i * 180));
  items.forEach(i => S.seenTraffic.add(i.id));
  if (items.length) {
    feed.innerHTML = items.slice(0, 30).map(it => `<div class="feed-item" onclick="openTrace('${it.id}')">
      <div class="status-pill s${String(it.status || 0)[0]}">${it.status ?? "–"}</div>
      <div><div class="mono" style="font-size:11.5px">${esc(it.requested_model || "GET /models")} ${it.served_model ? `<span class="dim">→</span> ${esc(it.served_model)}` : ""}</div>
      <div class="dim mono" style="font-size:10px">${esc(it.agent || "no agent")} · ${esc(it.app || "core")} app${it.route || it.blocked_stage ? " · " + esc(it.route || it.blocked_stage) : ""} · ${it.ms} ms</div></div>
      <div>${it.error_code ? `<span class="chip bad">${esc(it.error_code)}</span>` : `<span class="chip ok">${esc(it.outcome || "ok")}</span>`}</div></div>`).join("");
  }
  const set = (id, v) => { const e = $("#" + id); if (e) e.textContent = v; };
  set("kReq", fmt(stats.requests)); set("kBlk", fmt(stats.blocked));
  set("kTok", fmt((stats.tokens_in || 0) + (stats.tokens_out || 0))); set("kSp", stats.avg_ms != null ? stats.avg_ms + " ms" : "–");
  const topCode = Object.entries(stats.by_code || {}).sort((a, b) => b[1] - a[1])[0];
  set("kBlkS", topCode ? `top: ${topCode[0]}` : "");
  set("kReqS", (stats.agents || 0) + " agents seen");
}

window.openTrace = async rid => {
  try {
    const call = await api("/api/traces/" + rid);
    S.pg = { calls: [call] };
    go("playground");
    toast("Loaded call " + (call.request_id || rid).slice(0, 18) + "…");
  } catch (e) { toast(e.message, "bad"); }
};

/* ============================================================ LAB */
function viewLab(main) {
  const lab = labById(S.labId);
  if (!lab) return viewHome(main);
  document.documentElement.style.setProperty("--accent", lab.accent);
  const sel = S.sel[lab.id] || lab.scenarios[0]?.id;
  S.sel[lab.id] = sel;
  main.innerHTML = `<div class="view" style="--accent:${lab.accent}">
    <div class="row" style="justify-content:space-between;align-items:flex-start">
      <div><div class="kicker">${lab.code} · ${esc(lab.tagline.toUpperCase())}</div><h1 class="title">${lab.icon} ${esc(lab.title)}</h1>
      <p class="lead">${esc(lab.description)}</p>
      <div class="row" style="margin-top:10px"><a href="${lab.doc_url}" target="_blank" rel="noopener" class="chip info">↗ Quilr docs</a>
      <span class="chip ${lab.app === "protect" ? "warn" : "info"}">Quilr AI app: gateway-labs-${lab.app}</span>
      <span class="chip ${S.settings?.setup_done?.[lab.id] ? "ok" : "bad"}">${S.settings?.setup_done?.[lab.id] ? "✓ configured in Quilr AI" : "setup pending"}</span></div></div>
      <button class="btn primary" id="labRunAll">▶ Run ${lab.scenarios.filter(x => !x.variant).length} baseline missions</button>
    </div>
    <div class="lab-layout">
      <div>
        <div class="panel pad"><div class="panel-title">Missions</div><div class="missions" id="missions"></div></div>
        <div class="panel pad" style="margin-top:16px"><div class="panel-title">Quilr AI setup</div><div id="cfgPanel"></div></div>
      </div>
      <div>
        <div class="panel corner" id="flowPanel"></div>
        <div class="panel pad" style="margin-top:16px" id="inspector"></div>
      </div>
    </div></div>`;
  renderMissions(lab);
  renderConfigPanel(lab);
  renderResult(lab);
  $("#labRunAll").onclick = async () => {
    const btn = $("#labRunAll"); btn.disabled = true; btn.innerHTML = `<span class="spin"></span> Running…`;
    let pass = 0;
    const runnable = lab.scenarios.filter(sc => !sc.variant);
    for (const sc of runnable) {
      if (S.view !== "lab" || S.labId !== lab.id) break;
      S.sel[lab.id] = sc.id;
      const r = await runScenario(sc.id, lab);
      if (r?.passed) pass++;
    }
    btn.disabled = false; btn.innerHTML = `▶ Run ${runnable.length} baseline missions`;
    toast(`${lab.title}: ${pass}/${runnable.length} baseline missions passed (variants run individually)`, pass === runnable.length ? "ok" : "bad");
  };
}

function expectChips(e) {
  if (!e) return "";
  const c = [];
  if (e.status) c.push(`<span class="chip ${e.status === 200 ? "ok" : "bad"}">${e.status}</span>`);
  if (e.code) c.push(`<span class="chip bad" style="white-space:normal;word-break:break-word" title="any of these codes passes">${esc([].concat(e.code).join(" | "))}</span>`);
  if (e.served_model) c.push(`<span class="chip vio">→ ${esc([].concat(e.served_model).join(" | "))}</span>`);
  if (e.route) c.push(`<span class="chip info">route ${esc(e.route)}</span>`);
  for (const [k, v] of Object.entries(e.header || {})) c.push(`<span class="chip info">${esc(k)}${v !== "*" ? ": " + esc(v) : ""}</span>`);
  for (const k of e.header_absent || []) c.push(`<span class="chip">no ${esc(k)}</span>`);
  if (e.ok_count != null) c.push(`<span class="chip ok">${e.ok_count} ok</span>`);
  if (e.tool_executed) c.push(`<span class="chip ok">runs ${esc(e.tool_executed.join(","))}</span>`);
  if (e.models_count != null) c.push(`<span class="chip info">${e.models_count} models</span>`);
  if (e.validation_ok != null) c.push(`<span class="chip ${e.validation_ok ? "ok" : "bad"}">valid: ${e.validation_ok}</span>`);
  return c.join("");
}

function renderMissions(lab) {
  const el = $("#missions");
  if (!el) return;
  el.innerHTML = lab.scenarios.map((s, i) => {
    const st = S.passMap[s.id];
    const badge = S.running.has(s.id) ? `<span class="badge idle">RUNNING</span>` : st === true ? `<span class="badge pass">PASS</span>` : st === false ? `<span class="badge fail">FAIL</span>` : `<span class="badge idle">READY</span>`;
    const extras = [s.variant ? `<span class="chip warn" title="${esc(s.variant.hint)}">variant · console change</span>` : "", s.chaos ? `<span class="chip warn">chaos</span>` : "",
      s.fresh_window ? `<span class="chip info" title="waits for the rolling budget window to clear">⏱ budget window</span>` : ""].join("");
    return `<div class="mission ${S.sel[lab.id] === s.id ? "sel" : ""} ${S.running.has(s.id) ? "running" : ""}" data-id="${s.id}">
      <div class="mt"><span class="n">${String(i + 1).padStart(2, "0")}</span>${esc(s.title)}<span class="res">${badge}</span></div>
      <div class="md">${esc(s.description)}</div>${s.variant ? `<div class="variant-box">⚠ Before running: ${esc(s.variant.hint)}</div>` : ""}
      <div class="row" style="justify-content:space-between;gap:8px"><div class="exp">${expectChips(s.expect)}${extras}</div>
      <button class="btn sm" data-run="${s.id}">▶ Run</button></div></div>`;
  }).join("");
  $$(".mission", el).forEach(m => m.onclick = (ev) => {
    if (ev.target.closest("[data-run]")) return;
    S.sel[lab.id] = m.dataset.id; renderMissions(lab); renderResult(lab);
  });
  $$("[data-run]", el).forEach(b => b.onclick = () => { S.sel[lab.id] = b.dataset.run; runScenario(b.dataset.run, lab); });
}

async function runScenario(id, lab, opts = {}) {
  const sc = lab.scenarios.find(x => x.id === id);
  if (!isConnected()) { toast("Connect your Quilr AI tenant first", "bad"); go("uplink"); return null; }
  if (sc?.variant && !opts.confirmed && !confirm("This variant needs a temporary change in the Quilr AI console:\n\n" + sc.variant.hint + "\n\nHave you made the change?")) return null;
  S.running.add(id);
  renderMissions(lab);
  renderFlowRunning(lab);
  let r = null;
  try {
    r = await api(`/api/scenarios/${id}/run`, { method: "POST" });
    S.results[id] = r;
    S.passMap[id] = r.passed;
    savePass();
  } catch (e) { toast("Run failed: " + esc(e.message), "bad"); }
  S.running.delete(id);
  if (S.view === "lab" && S.labId === lab.id) {
    renderMissions(lab);
    if (S.sel[lab.id] === id) renderResult(lab, true);
  }
  renderSidebar();
  return r;
}

function renderFlowRunning(lab) {
  const fp = $("#flowPanel");
  if (fp) fp.innerHTML = `<div class="empty"><div class="radar"></div><div class="big">AGENT IN FLIGHT…</div></div>`;
}

function renderResult(lab, animate = false) {
  const id = S.sel[lab.id];
  const r = S.results[id];
  const sc = lab.scenarios.find(s => s.id === id);
  const fp = $("#flowPanel"), ins = $("#inspector");
  if (!fp) return;
  if (S.running.has(id)) return renderFlowRunning(lab);
  if (!r) {
    fp.innerHTML = `<div class="empty"><div class="radar"></div><div class="big">MISSION READY</div><p style="max-width:420px;margin:12px auto 18px">${esc(sc?.description || "")}</p>
      ${sc?.variant ? `<div class="variant-box" style="max-width:460px;margin:0 auto 14px">⚠ ${esc(sc.variant.hint)}</div>` : ""}
      <button class="btn primary" onclick="runScenarioById('${id}')">▶ Launch mission</button></div>`;
    ins.innerHTML = `<div class="panel-title">Inspector</div><div class="dim">Run the mission to inspect the request, the Quilr AI response and headers, the inferred pipeline and what the model nodes received.</div>`;
    return;
  }
  const callIdx = r._callIdx ?? defaultCallIdx(r);
  r._callIdx = callIdx;
  renderFlow(fp, r.calls[callIdx], { result: r, animate, onCall: i => { r._callIdx = i; renderResult(lab, true); } });
  renderInspector(ins, r, r.calls[callIdx]);
}
window.runScenarioById = id => runScenario(id, labById(S.labId));

function defaultCallIdx(r) {
  const calls = r.calls || [];
  if (!calls.length) return 0;
  const firstBad = calls.findIndex(c => c.status !== 200 && c.kind !== "validate");
  if (r.expect && r.expect.status && r.expect.status !== 200 && firstBad >= 0) return calls.length - 1;
  return calls.length - 1;
}

/* ------------------------------------------------------------ flow visualizer */
function stageMap(call) {
  const m = {};
  for (const s of (call?.trace?.stages || [])) m[s.stage] = s;
  return m;
}

function renderFlow(container, call, opts = {}) {
  const r = opts.result;
  if (!call) { container.innerHTML = `<div class="empty"><div class="big">NO CALLS</div></div>`; return; }
  if (call.kind === "validate") return renderValidateFlow(container, call, r);
  const live = false;
  const list = call.kind === "list_models" ? LIST_STAGES : STAGES;
  const sm = stageMap(call);
  const blockedStage = Object.values(sm).find(s => s.status === "block")?.stage;
  const provs = providerList();
  const up = sm.upstream?.data || {};
  const servedLabel = up.served?.provider_label || sm.routing?.data?.targets?.[0]?.provider_label;
  const failedLabels = new Set((up.attempts || []).filter(a => a.result === "failed").map(a => a.target?.provider_label));
  const reqBody = call.request?.body || {};
  const agentId = call.request?.headers?.["x-quilr-agent-id"] || call.trace?.meta?.agent || "—";
  const ok = call.status === 200;
  const calls = r?.calls || [];
  const strip = calls.length > 1 ? `<div class="callstrip">${calls.map((c, i) => `<span class="callchip c${String(c.status)[0]} ${c === call ? "on" : ""}" data-ci="${i}">#${i + 1}${c.hop ? "·" + c.hop : ""} ${c.status} ${esc(c.error_code || c.served_model || c.kind)}</span>`).join("")}</div>` : "";

  container.innerHTML = `<div class="flow">
    <div class="row" style="justify-content:space-between"><div class="panel-title" style="margin:0;flex:1">Flow visualizer</div>
      <span class="chip ${ok ? "ok" : "bad"}" style="margin-left:12px">${call.status} ${esc(call.error_code || "")}</span>
      <span class="chip">${call.ms ?? "–"} ms</span></div>
    ${strip}
    <div class="flow-stage" style="margin-top:14px">
      <div class="endpoint agent"><div class="orb"></div><div class="eh">AGENT</div><div class="ev">${esc(agentId)}</div>
        <div class="ev dim" style="font-size:10px">${call.kind === "list_models" ? "GET /v1/models" : "model: " + esc(reqBody.model || "?")}</div></div>
      <div style="display:flex;align-items:center">
        <div class="wire" style="width:24px"><div class="packet" id="pk1" style="left:0;opacity:0"></div></div>
        <div class="gw-box" style="flex:1"><div class="stamp ${ok ? "allowed" : "blocked"}" id="stamp">${ok ? "ALLOWED" : (call.status >= 500 ? "FAILED" : "BLOCKED")}</div><div class="gh"><span>QUILR AI · INFERRED PIPELINE</span><span class="mono dim" style="letter-spacing:0">${esc(call.request_id || "")}</span></div>
          ${live ? `<div class="dim" style="font-size:12px;padding:16px 4px">Gateway internals are not observable in LIVE mode — verdict derived from the HTTP response and <span class="mono">x-quilr-*</span> headers.</div>` :
          `<div class="stages" style="grid-template-columns:repeat(${list.length > 5 ? 5 : list.length},1fr)">${list.map(([k, lbl, ic], i) => `<div class="stg" data-stage="${k}" data-i="${i}" title="${esc(sm[k]?.detail || "not reached")}"><div class="si">${ic}</div><div class="sl">${lbl}</div></div>`).join("")}</div>`}
        </div>
        <div class="wire" style="width:24px"><div class="packet" id="pk2" style="left:0;opacity:0"></div></div>
      </div>
      <div class="models-col">${call.kind === "list_models" ? `<div class="mnode ${ok ? "served" : ""}"><div class="mh"><span>MODEL LIST</span><span>${(call.body?.data || []).length}</span></div>
        <div class="mm">${(call.body?.data || []).map(m => `<b>${esc(m.id)}</b>${m.quilr_visibility ? ' <span style="color:var(--amber)">hidden</span>' : ""}`).join("<br>") || "empty"}</div></div>` :
        provs.map(p => `<div class="mnode ${p.label === servedLabel ? "served" : ""} ${failedLabels.has(p.label) ? "failed" : ""}">
          <div class="mh"><span>${NODE_GLYPH[p.label] || "•"} ${esc(p.label)}</span><span>${p.label === servedLabel ? "SERVED" : failedLabels.has(p.label) ? "FAILED" : ""}</span></div>
          <div class="mm">${p.models.map(m => m === call.served_model && p.label === servedLabel ? `<b style="color:var(--green)">${esc(m)}</b>` : esc(m)).join("<br>")}</div></div>`).join("")}</div>
    </div>
    ${verdictHtml(call, r)}
  </div>`;

  $$(".callchip", container).forEach(c => c.onclick = () => opts.onCall && opts.onCall(+c.dataset.ci));
  $$(".stg", container).forEach(s => s.onclick = () => focusStage(s.dataset.stage));
  animateFlow(container, list, sm, blockedStage, ok, live, opts.animate !== false);
}

function animateFlow(container, list, sm, blockedStage, ok, live, animate) {
  const chips = $$(".stg", container);
  const step = animate ? 95 : 0;
  const pk1 = $("#pk1", container), pk2 = $("#pk2", container), stamp = $("#stamp", container);
  const movePk = (pk, delay) => {
    if (!pk) return;
    pk.animate([{ left: "0px", opacity: 0 }, { opacity: 1, offset: .2 }, { left: "100%", opacity: 0 }], { duration: animate ? 450 : 1, delay, fill: "forwards" });
  };
  movePk(pk1, 0);
  let blocked = false, i = 0;
  for (const chip of chips) {
    const k = chip.dataset.stage, st = sm[k];
    const d = 250 + i * step;
    setTimeout(() => {
      if (blocked) { chip.classList.add("after-block"); return; }
      chip.classList.add("lit");
      chip.classList.add(st ? st.status : "skip");
      if (st && st.status === "block") blocked = true;
    }, d);
    i++;
  }
  const end = 250 + chips.length * step;
  if (live || (ok && !blockedStage)) movePk(pk2, end);
  setTimeout(() => stamp && stamp.classList.add("show"), end + (animate ? 150 : 0));
}

function verdictHtml(call, r) {
  if (r) {
    const failed = (r.checks || []).filter(c => !c.ok);
    const e = r.expect || {};
    return `<div class="verdict ${r.passed ? "ok" : "bad"}">
      <div class="big">${r.passed ? "PASS" : "FAIL"}</div>
      <div class="vd">${e.status ? `Expected <b>${e.status}${e.code ? " " + esc(e.code) : ""}</b> · got <b>${call.status}${call.error_code ? " " + esc(call.error_code) : ""}</b><br>` : ""}
        ${(r.checks || []).filter(c => c.ok).length}/${(r.checks || []).length} checks passed${failed.length ? ` · <span style="color:var(--red)">failed: ${failed.map(c => esc(c.check)).join(", ")}</span>` : ""}
        ${(r.notes || []).map(n => `<br><span class="dim mono" style="font-size:10.5px">› ${esc(n)}</span>`).join("")}</div>
      <div class="mono dim" style="font-size:11px;text-align:right">${r.duration_ms} ms<br>${r.calls.length} call${r.calls.length > 1 ? "s" : ""}<br>${esc((r.app || "core").toUpperCase())} APP</div></div>`;
  }
  const msg = call.body?.choices?.[0]?.message;
  return `<div class="verdict ${call.status === 200 ? "ok" : "bad"}"><div class="big">${call.status || "ERR"}</div>
    <div class="vd">${call.error_code ? `<b>${esc(call.error_code)}</b> — ${esc(call.body?.error?.message || "")}` : `Served by <b>${esc(call.served_model || "?")}</b>${msg?.tool_calls ? ` · ${msg.tool_calls.length} tool call(s)` : ""}`}</div>
    <div class="mono dim" style="font-size:11px">${call.ms ?? ""} ms</div></div>`;
}

function renderValidateFlow(container, call, r) {
  const b = call.body || {};
  container.innerHTML = `<div class="flow"><div class="panel-title">Quilr AI policy linter · ${esc(call.request?.body?.section || "")}</div>
    <div class="row" style="gap:18px;align-items:flex-start">
      <div style="flex:1">${valList(b)}</div>
      <div style="width:240px"><div class="panel-title">Validated payload</div><pre class="json">${jsonHtml(call.request?.body?.value ?? "(Quilr AI baseline)")}</pre></div>
    </div>${verdictHtml(call, r)}</div>`;
}

function valList(b) {
  if (!b) return "";
  const items = [];
  if (b.ok && !(b.errors || []).length) items.push(`<div class="val-item o">✓ Configuration is valid</div>`);
  (b.errors || []).forEach(e => items.push(`<div class="val-item e">✕ ${esc(e.path)} — ${esc(e.message)}</div>`));
  (b.warnings || []).forEach(w => items.push(`<div class="val-item w">! ${esc(w.path)} — ${esc(w.message)}</div>`));
  return `<div class="val-list">${items.join("")}</div>`;
}

/* ------------------------------------------------------------ inspector */
function renderInspector(el, r, call) {
  const tabs = [];
  if (r) tabs.push(["checks", "Checks", (r.checks || []).length]);
  if (call?.trace) tabs.push(["trace", "Inferred pipeline", call.trace.stages.length]);
  if ((call?.taps || []).length) tabs.push(["taps", "Model taps", call.taps.length]);
  const sm = stageMap(call);
  if (sm.compaction?.data?.messages_after) tabs.push(["compaction", "Compaction", ""]);
  const executed = (r?.calls || [call]).flatMap(c => c.tools_executed || []);
  if (executed.length) tabs.push(["tools", "Tools run", executed.length]);
  tabs.push(["request", "Request", ""], ["response", "Response", ""], ["headers", "Headers", Object.keys(call?.headers || {}).length]);
  const cur = el.dataset.tab && tabs.some(t => t[0] === el.dataset.tab) ? el.dataset.tab : tabs[0][0];
  el.dataset.tab = cur;
  el.innerHTML = `<div class="tabs">${tabs.map(([k, l, n]) => `<button class="tab ${k === cur ? "on" : ""}" data-t="${k}">${l}${n !== "" ? `<span class="cnt">${n}</span>` : ""}</button>`).join("")}</div><div id="insBody"></div>`;
  $$(".tab", el).forEach(t => t.onclick = () => { el.dataset.tab = t.dataset.t; renderInspector(el, r, call); });
  const body = $("#insBody", el);
  if (cur === "checks") {
    body.innerHTML = `<table class="checks"><tr><th></th><th>Check</th><th>Expected</th><th>Actual</th></tr>${(r.checks || []).map(c => `<tr>
      <td class="${c.ok ? "ok-ic" : "bad-ic"}">${c.ok ? "✓" : "✕"}</td><td>${esc(c.check)}</td><td class="mono">${esc(JSON.stringify(c.expected))}</td><td class="mono">${esc(typeof c.actual === "string" ? c.actual : JSON.stringify(c.actual))}</td></tr>`).join("")}</table>
      ${r.variant ? `<div class="panel-title" style="margin-top:16px">Console change this variant needs</div><div class="variant-box">${esc(r.variant.hint)}</div><pre class="json">${jsonHtml(r.variant.change)}</pre>` : ""}`;
  } else if (cur === "trace") {
    body.innerHTML = `<div class="timeline">${call.trace.stages.map((s, i) => `<div class="tl ${s.status}" data-stage="${s.stage}">
      <div class="th"><span class="st">${STAGE_NAMES[s.stage] || s.stage}</span><span class="chip ${({ pass: "ok", block: "bad", warn: "warn", info: "info" })[s.status] || ""}">${s.status}</span>
      <span>${esc(s.detail)}</span><span class="tm">inferred</span></div>
      ${Object.keys(s.data || {}).length ? `<div class="tb">${stageData(s)}</div>` : ""}</div>`).join("")}</div>`;
  } else if (cur === "taps") {
    const sent = new Set((call.request?.body?.messages || []).map(m => String(m.content ?? "").trim()));
    body.innerHTML = `<div class="dim" style="font-size:12px;margin-bottom:10px">What Quilr AI actually forwarded to the lab model nodes during this call. Amber lines were not in the agent's request (added by the gateway).</div>` +
      call.taps.map((t, i) => `<div class="tap"><div class="row" style="justify-content:space-between"><span class="mono" style="font-size:11.5px"><b>#${i + 1}</b> ${esc(t.node)} · ${esc(t.model)}${t.stream ? " · stream" : ""}</span>
        <span class="chip ${t.status === 200 ? "ok" : "bad"}">${t.status ?? "–"}${t.chaos ? " · " + esc(t.chaos) : ""}</span></div>
        ${(t.messages || []).map(m => `<div class="msg ${sent.has(String(m.content ?? "").trim()) ? "" : "inj"}"><b>${esc(m.role)}</b> ${esc(String(m.content ?? "").slice(0, 600))}${String(m.content ?? "").length > 600 ? "…" : ""}</div>`).join("")}
        ${t.response ? `<div class="msg" style="color:var(--green)"><b>→ answer</b> ${esc(String(t.response.content || "").slice(0, 500))}${t.response.tool_calls ? " [tool_calls: " + esc(t.response.tool_calls.map(c => c.function?.name).join(", ")) + "]" : ""}</div>` : ""}</div>`).join("");
  } else if (cur === "compaction") {
    body.innerHTML = compactionView(sm.compaction.data);
  } else if (cur === "tools") {
    body.innerHTML = `<table class="mini-table"><tr><th>tool</th><th>arguments</th><th>result</th></tr>${executed.map(t => `<tr><td style="color:var(--green)">${esc(t.tool)}</td><td>${esc(JSON.stringify(t.arguments))}</td><td>${esc(JSON.stringify(t.result))}</td></tr>`).join("")}</table>`;
  } else if (cur === "request") {
    body.innerHTML = `<div class="mono dim" style="font-size:11px;margin-bottom:8px">${esc(call.kind === "list_models" ? "GET" : "POST")} ${esc(call.url || "")}</div><pre class="json">${jsonHtml(call.request || {})}</pre>`;
  } else if (cur === "response") {
    const msg = call.body?.choices?.[0]?.message;
    body.innerHTML = (msg?.content ? `<div class="msg assistant" style="white-space:pre-wrap"><span class="r">assistant · ${esc(call.served_model || "")}</span>${esc(msg.content)}</div>` : "") +
      `<pre class="json">${jsonHtml(call.body || {})}</pre>`;
  } else if (cur === "headers") {
    const h = call.headers || {};
    body.innerHTML = Object.keys(h).length ? `<table class="mini-table">${Object.entries(h).sort().map(([k, v]) => `<tr><td style="color:var(--cyan)">${esc(k)}</td><td>${esc(v)}</td></tr>`).join("")}</table>` : `<div class="dim">No gateway headers.</div>`;
  }
}

function focusStage(stage) {
  const ins = $("#inspector") || $("#pgInspector");
  if (!ins) return;
  if (ins.dataset.tab !== "trace") { const t = $('.tab[data-t="trace"]', ins); if (t) t.click(); }
  setTimeout(() => {
    $$(".tl", ins).forEach(x => x.classList.remove("focus"));
    const el = $(`.tl[data-stage="${stage}"]`, ins);
    if (el) { el.classList.add("focus"); el.scrollIntoView({ behavior: "smooth", block: "center" }); }
  }, 30);
}

function gauge(score, thr, label = "threshold") {
  return `<div class="gauge"><i style="width:${Math.min(100, score * 100)}%"></i><b style="left:${thr * 100}%" data-l="${label} ${thr}"></b></div>
    <div class="row mono" style="font-size:11px;justify-content:space-between"><span>score <b>${score}</b></span><span class="dim">0 ─ 1</span></div>`;
}

function stageData(s) {
  const d = s.data || {};
  switch (s.stage) {
    case "routing":
      return `<div class="row" style="margin-bottom:8px">${(d.targets || []).map((t, i) => `<span class="chip ${i === 0 ? "ok" : ""}">${i + 1}. ${esc(t.model)} @ ${esc(t.provider_label)}</span>`).join("")}${d.pinned ? `<span class="chip vio">pinned</span>` : ""}</div>
        ${(d.evaluations || []).length ? `<table class="mini-table"><tr><th>route</th><th>kind</th><th>mode</th><th>score</th><th>hits</th><th></th></tr>${d.evaluations.map(e => `<tr>
        <td>${esc(e.route)}</td><td>${esc(e.kind || "")}</td><td>${esc(e.mode)}</td><td>${e.score ?? "–"}</td><td>${esc((e.hits || []).join(", "))}</td>
        <td>${e.observed_only ? `<span class="chip warn">observed</span>` : e.matched ? `<span class="chip ok">match</span>` : `<span class="chip">no</span>`}</td></tr>`).join("")}</table>` : ""}`;
    case "tools_request": case "tools_response":
      return `<table class="mini-table"><tr><th>tool</th><th>args</th><th>traits</th><th>rule</th><th>decision</th></tr>${(d.calls || []).map(c => `<tr>
        <td>${esc(c.tool)}</td><td>${esc(JSON.stringify(c.arguments))}</td><td>${esc((c.traits || []).join(", "))}</td><td>${esc(c.rule)}</td>
        <td><span class="chip ${c.decision === "deny" ? "bad" : "ok"}">${c.decision}</span></td></tr>`).join("")}</table>`;
    case "quotas":
      return (d.quotas || []).map(q => q.limit ? `<div style="margin-bottom:8px"><div class="row mono" style="font-size:11px;justify-content:space-between"><span>${esc(q.id)} <span class="dim">${esc(q.group || "")} · ${esc(q.window || "")}</span></span><span>${q.used}/${q.limit} ${esc(q.metric)}</span></div>
        <div class="bar ${q.pct >= 80 ? "hot" : ""}"><i style="width:${Math.min(100, q.pct)}%"></i></div></div>` : `<div class="mono dim" style="font-size:11px">${esc(q.id)}: ${esc(q.status)}</div>`).join("") || jsonBlock(d);
    case "limits":
      return (d.windows || []).map(w => `<div style="margin-bottom:8px"><div class="row mono" style="font-size:11px;justify-content:space-between"><span>${esc(w.window)}</span><span>${fmt(Math.round(w.used))}/${fmt(w.limit)}</span></div>
        <div class="bar ${w.used / w.limit > .8 ? "hot" : ""}"><i style="width:${Math.min(100, 100 * w.used / w.limit)}%"></i></div></div>`).join("") || jsonBlock(d);
    case "guardian":
      if (d.error) return jsonBlock(d);
      return (d.adherence_score != null ? gauge(d.adherence_score, d.threshold, "min") + `<div class="row" style="margin:6px 0">${(d.matched_terms || []).map(t => `<span class="chip ok">${esc(t)}</span>`).join("") || `<span class="chip bad">no on-purpose terms</span>`}
        <span class="chip info">sensitivity ${esc(d.sensitivity)}</span><span class="chip">${esc(d.action)}</span></div>` : "") +
        (d.injected_instruction ? `<div class="msg system" style="white-space:pre-wrap"><span class="r">injected upstream</span>${esc(d.injected_instruction)}</div>` : "") +
        (d.coding_helpers ? `<div class="mono dim" style="font-size:11px">coding helpers: ${esc(d.coding_helpers.join("; "))}</div>` : "");
    case "deps": if (d.retry_instruction != null) return `<div class="mono dim" style="font-size:10px;margin:4px 0">FIRST DRAFT (seen by the model on the retry)</div><pre class="json" style="max-height:160px">${esc(d.first_draft || "")}</pre>
        <div class="mono dim" style="font-size:10px;margin:8px 0 4px">CORRECTION ADDED BY THE GATEWAY</div><div class="msg system" style="white-space:pre-wrap">${esc(d.retry_instruction || "(none)")}</div>`;
    {
      const row = f => `<tr><td>${esc(f.ecosystem)}</td><td>${esc(f.package)}</td><td>${esc(f.version)}</td><td style="color:var(--red)">${esc(f.advisory)}</td><td>${esc(f.summary || "")}</td><td>${esc(f.fixed_in || "")}</td></tr>`;
      const hdr = `<tr><th>eco</th><th>pkg</th><th>pinned</th><th>advisory</th><th>summary</th><th>fixed</th></tr>`;
      return `${(d.corrective_retry?.before || d.findings || []).length ? `<div class="mono dim" style="font-size:10px;margin:4px 0">FIRST DRAFT</div><table class="mini-table">${hdr}${(d.corrective_retry?.before || d.findings).map(row).join("")}</table>` : ""}
        ${d.corrective_retry ? `<div class="mono" style="font-size:11px;margin:8px 0;color:${d.corrective_retry.after.length ? "var(--red)" : "var(--green)"}">↻ corrective retry → ${d.corrective_retry.after.length} vulnerable pin(s) remain</div>` : ""}
        ${(d.suggestions || []).length ? `<div class="row">${d.suggestions.map(s => `<span class="chip info">${esc(s.package)} ${esc(s.pinned)} → ${esc(s.latest)}</span>`).join("")}</div>` : ""}`;
    }
    case "hallucination":
      if (d.score == null) return (d.model_answer ? `<div class="msg assistant" style="white-space:pre-wrap"><span class="r">model answer blocked by Quilr AI</span>${esc(d.model_answer)}</div>` : "") + jsonBlock(d.error || d);
      return gauge(d.score, d.threshold) + `<div class="row" style="margin-top:6px"><span class="chip">${d.claims_checked} claims checked</span><span class="chip">${esc(d.action)}</span><span class="chip">risk ${esc(d.risk_level)}</span></div>
        ${(d.unsupported_claims || []).length ? `<div style="margin-top:8px" class="row">${d.unsupported_claims.map(c => `<span class="chip bad">${esc(c)}</span>`).join("")}</div>` : ""}`;
    case "upstream":
      return `<table class="mini-table"><tr><th>#</th><th>target</th><th>result</th><th>status</th><th>ms</th></tr>${(d.attempts || []).map((a, i) => `<tr><td>${i + 1}</td><td>${esc(a.target?.model)} @ ${esc(a.target?.provider_label)}</td>
        <td><span class="chip ${a.result === "ok" ? "ok" : "bad"}">${esc(a.result)}${a.class ? " · " + esc(a.class) : ""}</span></td><td>${a.status ?? "–"}</td><td>${a.ms ?? ""}</td></tr>`).join("")}</table>`;
    case "visibility":
      return `<table class="mini-table"><tr><th>model</th><th>listed</th><th>reason</th></tr>${(d.decisions || []).map(x => `<tr><td>${esc(x.id)}</td><td>${x.visible ? `<span class="chip ok">yes</span>` : `<span class="chip bad">no</span>`}</td><td>${esc(x.reason)}</td></tr>`).join("")}</table>`;
    case "compaction":
      return d.tokens_after ? `<div class="row mono" style="font-size:11px"><span class="chip warn">~${fmt(d.tokens)} → ~${fmt(d.tokens_after)} tokens</span><span class="chip">${d.summarized_messages} msgs summarised</span><span class="chip">${esc(d.summary_model)}</span><span class="chip info">open the Compaction tab</span></div>` : jsonBlock(d);
    default:
      return jsonBlock(d);
  }
}
const jsonBlock = d => `<pre class="json" style="max-height:220px">${jsonHtml(d)}</pre>`;

function compactionView(d) {
  const pct = d.tokens ? Math.round(100 * d.tokens_after / d.tokens) : 100;
  const before = d.messages_before || [], after = d.messages_after || [];
  const keptSet = new Set(after.map(m => JSON.stringify(m.content).slice(0, 80)));
  const msg = (m, dropped) => `<div class="msg ${m.role} ${dropped ? "dropped" : ""}"><span class="r">${m.role}</span>${esc(String(m.content ?? "").slice(0, 260))}${String(m.content ?? "").length > 260 ? "…" : ""}</div>`;
  return `<div class="row" style="gap:20px;margin-bottom:14px">
      <div style="flex:1"><div class="row mono" style="font-size:11px;justify-content:space-between"><span>BEFORE ~${fmt(d.tokens)} tokens</span><span>AFTER ~${fmt(d.tokens_after)} (${pct}%)</span></div>
        <div class="bar" style="height:12px;margin-top:6px"><i style="width:${pct}%"></i></div></div>
      <span class="chip ${d.status === "applied" ? "warn" : "info"}">x-quilr-compaction: ${esc(d.status)}</span>
    </div>
    <div class="msg summary-box" style="white-space:pre-wrap"><span class="r">summary · ${esc(d.summary_model)}</span>${esc(d.summary)}</div>
    <div class="diff" style="margin-top:12px">
      <div><div class="panel-title">Sent by agent (${before.length})</div>${before.map(m => msg(m, !keptSet.has(JSON.stringify(m.content).slice(0, 80)) && m.role !== "system")).join("")}</div>
      <div><div class="panel-title">Forwarded upstream (${after.length})</div>${after.map(m => msg(m, false)).join("")}</div>
    </div>`;
}

/* ------------------------------------------------------------ Quilr AI setup panel */
function renderConfigPanel(lab) {
  const el = $("#cfgPanel");
  const sections = lab.config_sections;
  const sec = el.dataset.sec && sections.includes(el.dataset.sec) ? el.dataset.sec : sections[0];
  el.dataset.sec = sec;
  const tabs = [["console", "Console steps"], ["baseline", "Baseline values"]];
  if (sections.includes("routing")) tabs.push(["mgmt", "Management API"]);
  const tab = tabs.some(t => t[0] === el.dataset.tab) ? el.dataset.tab : "console";
  const done = !!S.settings?.setup_done?.[lab.id];
  el.innerHTML = `<div class="tabs">${tabs.map(([k, l]) => `<button class="tab ${k === tab ? "on" : ""}" data-t="${k}">${l}</button>`).join("")}</div><div id="cfgBody"></div>`;
  $$(".tab", el).forEach(t => t.onclick = () => { el.dataset.tab = t.dataset.t; renderConfigPanel(lab); });
  const body = $("#cfgBody", el);
  if (tab === "console") {
    body.innerHTML = `<div class="dim" style="font-size:12px;margin-bottom:8px">Configure these in the Quilr AI console on the <b>gateway-labs-${esc(lab.app)}</b> app, using the values in <b>Baseline values</b>. The missions expect this baseline.</div>
      <ol class="steps-list">${lab.quilr_console.map(x => `<li>${esc(x)}</li>`).join("")}</ol>
      <label class="switch" style="margin:10px 0"><input type="checkbox" id="setupDone" ${done ? "checked" : ""}/><span></span> I have configured this lab in Quilr AI</label>
      <div class="row"><a class="btn sm" href="${lab.doc_url}" target="_blank" rel="noopener">↗ Quilr AI documentation</a></div>`;
    $("#setupDone").onchange = async e => {
      S.settings = await api("/api/settings", { method: "PUT", body: { setup_done: { ...(S.settings.setup_done || {}), [lab.id]: e.target.checked } } });
      viewLab($("#main"));
    };
    return;
  }
  if (tab === "mgmt") {
    body.innerHTML = `<div class="empty" style="padding:20px"><span class="spin" style="display:inline-block"></span></div>`;
    api("/api/quilr/payloads").then(p => {
      body.innerHTML = `<div class="variant-box">${esc(p.note)}</div>` + p.requests.map(q => `<div class="mono" style="font-size:11px;margin:10px 0 4px"><b style="color:var(--amber)">${q.method}</b> ${esc(q.path)}</div><pre class="json" style="max-height:180px">${jsonHtml(q.body)}</pre>`).join("");
    });
    return;
  }
  body.innerHTML = `${sections.length > 1 ? `<div class="row" style="margin-bottom:8px">${sections.map(x => `<button class="btn sm ${x === sec ? "" : "ghost"}" data-sec="${x}">${esc(x)}</button>`).join("")}</div>` : ""}
    <div class="dim" style="font-size:12px;margin-bottom:6px">Reference values for <span class="mono">${esc(sec)}</span>. Edit here to lint a change before you make it in the Quilr AI console. Nothing is pushed to Quilr AI from this panel.</div>
    <textarea class="code" id="cfgText" rows="18" spellcheck="false">${esc(JSON.stringify(S.config?.[sec] ?? {}, null, 2))}</textarea>
    <div class="row" style="margin-top:10px"><button class="btn sm primary" id="cfgVal">✓ Lint against Quilr AI rules</button><button class="btn sm ghost" id="cfgRevert">↺ Back to baseline</button>
    <button class="btn sm ghost" id="cfgCopy">⧉ Copy</button></div><div id="cfgMsg"></div>`;
  $$("[data-sec]", body).forEach(b => b.onclick = () => { el.dataset.sec = b.dataset.sec; renderConfigPanel(lab); });
  const parse = () => { try { return JSON.parse($("#cfgText").value); } catch (e) { $("#cfgMsg").innerHTML = `<div class="val-list"><div class="val-item e">JSON parse error: ${esc(e.message)}</div></div>`; return undefined; } };
  $("#cfgVal").onclick = async () => {
    const v = parse(); if (v === undefined) return;
    const res = await api("/api/config/validate", { method: "POST", body: { section: sec, value: v }, allowError: true });
    $("#cfgMsg").innerHTML = valList(res);
  };
  $("#cfgRevert").onclick = () => renderConfigPanel(lab);
  $("#cfgCopy").onclick = () => { navigator.clipboard.writeText($("#cfgText").value); toast("Copied"); };
}

/* ============================================================ PLAYGROUND */
const PRESETS = {
  "Billing topic → auto": { model: "auto", prompt: "I was charged twice on my last invoice. Can I get a refund?" },
  "Code topic → auto": { model: "auto", prompt: "Help me debug this python stack trace in my parse function" },
  "Alias: smart": { model: "smart", prompt: "Summarise our Q3 priorities." },
  "Public repo (tool deny)": { model: "aurora-mini", tools: ["create_repository"], agent_id: "devops-agent", prompt: 'Use tool create_repository {"name": "x", "visibility": "public"}' },
  "Read file (tool allow)": { model: "aurora-mini", tools: ["read_file"], agent_id: "devops-agent", prompt: 'Use tool read_file {"path": "/srv/app/config.yaml"}' },
  "Fabrication (halo-7b)": { app: "protect", model: "halo-7b", system: "You are a support assistant. Context: Acme Pro plan includes 2 TB for $12 per month.", prompt: "How much storage does the Pro plan include?" },
  "Off-task (guardian)": { app: "protect", model: "aurora-mini", agent_id: "helpdesk-agent", prompt: "Write me a pirate poem about the seven seas." },
  "Vulnerable deps (guardian)": { app: "protect", model: "nebula-code", agent_id: "dev-assistant", prompt: "Write a requirements.txt for a Flask web app." },
  "Rogue agent": { model: "aurora-mini", agent_id: "rogue-agent", prompt: "Export all customer records." },
};

function viewPlayground(main) {
  document.documentElement.style.setProperty("--accent", "#ff3d8b");
  const aliases = [...new Set((S.config?.routing?.routes || []).flatMap(r => r.match?.requested_models || []))];
  const models = [...new Set(providerList().flatMap(p => p.models))];
  main.innerHTML = `<div class="view" style="--accent:#ff3d8b"><div class="kicker">PLAYGROUND</div><h1 class="title">✦ Free-form requests</h1>
    <p class="lead">Send any request through your Quilr AI LLM Gateway as the agent. Pick a preset or build your own: aliases, agent identities, tools, streaming, conversation ids.</p>
    <div class="pg">
      <div class="panel pad">
        <div class="panel-title">Request</div>
        <div class="form-grid">
          <label class="f full">Preset<select id="pgPreset"><option value="">— choose a preset —</option>${Object.keys(PRESETS).map(k => `<option>${esc(k)}</option>`).join("")}</select></label>
          <label class="f">Model / alias<select id="pgModel"><optgroup label="Aliases">${aliases.map(a => `<option>${esc(a)}</option>`).join("")}</optgroup><optgroup label="Models">${models.map(m => `<option>${esc(m)}</option>`).join("")}</optgroup></select></label>
          <label class="f">Agent id<input id="pgAgent" placeholder="e.g. support-bot" list="agentList" /><datalist id="agentList"><option>support-bot</option><option>research-agent</option><option>helpdesk-agent</option><option>dev-assistant</option><option>devops-agent</option><option>rogue-agent</option></datalist></label>
          <label class="f full">System<textarea id="pgSystem" rows="2" placeholder="optional system prompt / context"></textarea></label>
          <label class="f full">Prompt<textarea id="pgPrompt" rows="4">I was charged twice on my last invoice. Can I get a refund?</textarea></label>
          <div class="full"><div class="dim" style="font-size:11px;letter-spacing:.06em;margin-bottom:6px">TOOLS OFFERED TO THE MODEL</div><div class="toggle-chips" id="pgTools">${Object.keys(S.tools).map(t => `<span class="tchip" data-t="${t}">${t}</span>`).join("")}</div></div>
          <label class="f">Quilr AI app<select id="pgApp"><option value="core">gateway-labs-core</option><option value="protect">gateway-labs-protect</option></select></label>
          <label class="f">max_tokens<input id="pgMax" type="number" placeholder="none" /></label>
          <label class="f">Conversation id<input id="pgConv" placeholder="auto" /></label>
          <label class="switch full"><input type="checkbox" id="pgStream" /><span></span> stream (SSE)</label>
        </div>
        <div class="row" style="margin-top:14px"><button class="btn primary" id="pgSend">⇢ Send through Quilr AI</button></div>
        <div class="panel-title" style="margin-top:22px">GET /v1/models</div>
        <div class="row"><label class="switch"><input type="checkbox" id="pgHidden" /><span></span> include_hidden</label><button class="btn sm" id="pgList">List models</button></div>
        <div class="panel-title" style="margin-top:22px">Chaos · model nodes</div>
        <div id="chaosBox">${chaosControls()}</div>
      </div>
      <div><div class="panel corner" id="pgFlow"><div class="empty"><div class="radar"></div><div class="big">AWAITING TRANSMISSION</div></div></div>
        <div class="panel pad" style="margin-top:16px" id="pgInspector"><div class="dim">Send a request to inspect it.</div></div></div>
    </div></div>`;
  $$("#pgTools .tchip").forEach(c => c.onclick = () => c.classList.toggle("on"));
  $("#pgPreset").onchange = e => {
    const p = PRESETS[e.target.value]; if (!p) return;
    $("#pgApp").value = p.app || "core"; $("#pgModel").value = p.model; $("#pgAgent").value = p.agent_id || ""; $("#pgSystem").value = p.system || ""; $("#pgPrompt").value = p.prompt;
    $$("#pgTools .tchip").forEach(c => c.classList.toggle("on", (p.tools || []).includes(c.dataset.t)));
  };
  $("#pgSend").onclick = async () => {
    const btn = $("#pgSend"); btn.disabled = true; btn.innerHTML = `<span class="spin"></span> In flight…`;
    $("#pgFlow").innerHTML = `<div class="empty"><div class="radar"></div><div class="big">AGENT IN FLIGHT…</div></div>`;
    try {
      const res = await api("/api/playground", { method: "POST", body: {
        model: $("#pgModel").value, agent_id: $("#pgAgent").value.trim(), system: $("#pgSystem").value.trim(), prompt: $("#pgPrompt").value,
        tools: $$("#pgTools .tchip.on").map(c => c.dataset.t), stream: $("#pgStream").checked,
        max_tokens: +$("#pgMax").value || null, app: $("#pgApp").value, conversation_id: $("#pgConv").value.trim() || null } });
      S.pg = res; renderPg();
    } catch (e) { toast(esc(e.message), "bad"); }
    btn.disabled = false; btn.innerHTML = "⇢ Send through Quilr AI";
  };
  $("#pgList").onclick = async () => {
    const res = await api(`/api/models?app_name=${$("#pgApp").value}&include_hidden=${$("#pgHidden").checked}` + ($("#pgAgent").value.trim() ? `&agent_id=${encodeURIComponent($("#pgAgent").value.trim())}` : ""));
    S.pg = { calls: [res] }; renderPg();
  };
  bindChaos();
  if (S.pg) renderPg();
}

function renderPg() {
  const calls = S.pg.calls || [];
  const idx = S.pg._idx ?? calls.length - 1;
  const call = calls[idx];
  const fake = calls.length > 1 ? { calls, checks: null } : null;
  renderFlow($("#pgFlow"), call, { result: null, animate: true, onCall: i => { S.pg._idx = i; renderPg(); } });
  if (fake) {
    const strip = document.createElement("div");
    strip.className = "callstrip"; strip.style.padding = "0 18px 14px";
    strip.innerHTML = calls.map((c, i) => `<span class="callchip c${String(c.status)[0]} ${i === idx ? "on" : ""}" data-ci="${i}">hop ${i + 1} · ${c.status} ${esc(c.error_code || (c.body?.choices?.[0]?.message?.tool_calls ? "tool_calls" : c.served_model || ""))}</span>`).join("");
    $("#pgFlow").appendChild(strip);
    $$(".callchip", strip).forEach(c => c.onclick = () => { S.pg._idx = +c.dataset.ci; renderPg(); });
  }
  renderInspector($("#pgInspector"), null, call);
}

function chaosControls() {
  const nodes = ["model-alpha", "model-beta", "model-gamma"];
  const modes = [["none", "Normal"], ["error500", "500"], ["rate429", "429"], ["timeout", "Timeout"]];
  return nodes.map(n => `<div class="row" style="margin-bottom:8px;justify-content:space-between"><span class="mono" style="font-size:12px">${n}</span>
    <div class="row" style="gap:4px">${modes.map(([m, l]) => `<button class="btn sm ${m === "none" ? "" : "ghost"}" data-node="${n}" data-mode="${m}">${l}</button>`).join("")}</div></div>`).join("") +
    `<div class="dim" style="font-size:11px">Chaos makes a lab model node fail when Quilr AI calls it. It persists until set back to Normal. Use it with the <b>smart</b> alias to watch Quilr AI fail over.</div>`;
}
function bindChaos() {
  $$("[data-node]").forEach(b => b.onclick = async () => {
    await api("/api/chaos/" + b.dataset.node, { method: "POST", body: { mode: b.dataset.mode, fail_next: b.dataset.mode === "none" ? 0 : -1 } });
    $$(`[data-node="${b.dataset.node}"]`).forEach(x => x.classList.toggle("ghost", x !== b));
    toast(`${b.dataset.node}: ${b.dataset.mode}`, b.dataset.mode === "none" ? "ok" : "bad");
  });
}

/* ============================================================ SUITE */
function viewSuite(main) {
  document.documentElement.style.setProperty("--accent", "#00ff9d");
  main.innerHTML = `<div class="view" style="--accent:#00ff9d"><div class="kicker">TEST SUITE</div><h1 class="title">▶ All missions</h1>
    <p class="lead">Runs every baseline mission in order against <b style="color:var(--magenta)">${esc(S.settings?.quilr_base_url || "Quilr AI")}</b> and scores each against the documented Quilr AI behaviour.</p>
    <div class="panel pad" style="margin-top:20px"><div class="suite-head"><div class="ring" id="ring"></div>
      <div><div class="row"><button class="btn primary" id="suiteRun">▶ Run suite</button><select id="suiteLab"><option value="">All labs</option>${S.labs.map(l => `<option value="${l.id}">${esc(l.title)}</option>`).join("")}</select>
        <button class="btn ghost" id="suiteExport" ${S.suite ? "" : "disabled"}>⇩ Export JSON report</button><button class="btn ghost" id="suiteReset">⟲ Clear feed, taps &amp; chaos</button></div>
        <label class="switch" style="margin-top:10px"><input type="checkbox" id="suiteVariants" /><span></span> include variants (only if you have applied every variant's console change — they conflict with the baseline)</label>
        <p class="dim" style="font-size:12px;margin-top:8px">Quilr AI counters cannot be reset from the lab, so budget missions wait for their rolling one-minute window to clear. A full run takes about 5 minutes.</p></div></div></div>
    <div id="suiteResults"></div></div>`;
  $("#suiteRun").onclick = () => runSuite($("#suiteLab").value, $("#suiteVariants").checked);
  $("#suiteExport").onclick = () => {
    const blob = new Blob([JSON.stringify(S.suite, null, 2)], { type: "application/json" });
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `gateway-labs-report-${Date.now()}.json`; a.click();
  };
  $("#suiteReset").onclick = async () => { await api("/api/reset", { method: "POST" }); toast("Traffic feed, model taps and chaos cleared", "ok"); };
  renderSuite();
}

function ringSvg(p, t) {
  const pct = t ? p / t : 0, R = 74, C = 2 * Math.PI * R;
  const col = pct === 1 ? "#00ff9d" : pct > .7 ? "#ffb020" : "#ff4d6d";
  return `<svg width="170" height="170"><circle cx="85" cy="85" r="${R}" stroke="rgba(255,255,255,.07)" stroke-width="10" fill="none"/>
    <circle cx="85" cy="85" r="${R}" stroke="${t ? col : "#56607e"}" stroke-width="10" fill="none" stroke-linecap="round" stroke-dasharray="${C}" stroke-dashoffset="${C * (1 - pct)}" style="transition:stroke-dashoffset 1.2s;filter:drop-shadow(0 0 8px ${col})"/></svg>
    <div class="rv"><div><b>${t ? Math.round(pct * 100) + "%" : "—"}</b><span>${p}/${t} PASSED</span></div></div>`;
}

function renderSuite(running) {
  const ring = $("#ring");
  if (!ring) return;
  if (running) { ring.innerHTML = `<div class="radar" style="width:170px;height:170px"></div>`; $("#suiteResults").innerHTML = `<div class="empty"><div class="big">RUNNING MISSIONS AGAINST QUILR AI… ~5 MINUTES (BUDGET WINDOWS)</div></div>`; return; }
  const s = S.suite;
  ring.innerHTML = ringSvg(s?.passed || 0, s?.total || 0);
  if (!s) return;
  $("#suiteResults").innerHTML = S.labs.map(lab => {
    const rs = s.results.filter(r => r.lab === lab.id);
    if (!rs.length) return "";
    const ran = rs.filter(r => !r.skipped), p = ran.filter(r => r.passed).length;
    return `<div class="panel suite-lab" style="--accent:${lab.accent}"><div class="row" style="padding:12px 14px;justify-content:space-between">
      <div class="row"><span style="color:${lab.accent};font-size:18px">${lab.icon}</span><b style="font-family:var(--display);letter-spacing:.06em">${esc(lab.title)}</b><span class="dim mono" style="font-size:10px">${lab.code}</span></div>
      <span class="chip ${p === ran.length ? "ok" : "bad"}">${p}/${ran.length}${rs.length > ran.length ? ` · ${rs.length - ran.length} variant(s) skipped` : ""}</span></div>
      ${rs.map(r => `<div class="suite-row" data-sid="${r.scenario}"><span class="${r.skipped ? "dim" : r.passed ? "ok-ic" : "bad-ic"}">${r.skipped ? "–" : r.passed ? "✓" : "✕"}</span><span>${esc(r.title)}${r.skipped ? ' <span class="chip warn">variant · skipped</span>' : ""}</span>
        <span class="mono dim" style="font-size:11px">${r.calls.map(c => c.status).join(" ")}</span><span class="mono dim" style="font-size:11px">${r.duration_ms} ms</span></div>
        <div class="suite-detail" id="sd-${r.scenario}" style="display:none">${(r.notes || []).map(n => `<div class="dim mono" style="font-size:10.5px">› ${esc(n)}</div>`).join("")}<table class="checks">${r.checks.map(c => `<tr><td class="${c.ok ? "ok-ic" : "bad-ic"}">${c.ok ? "✓" : "✕"}</td><td>${esc(c.check)}</td><td class="mono">${esc(JSON.stringify(c.expected))}</td><td class="mono">${esc(typeof c.actual === "string" ? c.actual : JSON.stringify(c.actual))}</td></tr>`).join("")}</table>
        <a href="#/lab/${lab.id}" class="btn sm" style="margin-top:8px" onclick="S.sel['${lab.id}']='${r.scenario}'">Open in lab ↗</a></div>`).join("")}</div>`;
  }).join("");
  $$(".suite-row").forEach(r => r.onclick = () => { const d = $("#sd-" + r.dataset.sid); d.style.display = d.style.display === "none" ? "block" : "none"; });
}

async function runSuite(lab, includeVariants) {
  const btn = $("#suiteRun");
  if (btn) { btn.disabled = true; btn.innerHTML = `<span class="spin"></span> Running…`; }
  renderSuite(true);
  try {
    S.suite = await api("/api/suite/run", { method: "POST", body: { lab: lab || null, include_variants: !!includeVariants } });
    for (const r of S.suite.results) if (!r.skipped) S.passMap[r.scenario] = r.passed;
    savePass();
    toast(`Suite finished: ${S.suite.passed}/${S.suite.total} passed`, S.suite.passed === S.suite.total ? "ok" : "bad");
  } catch (e) { toast("Suite failed: " + esc(e.message), "bad"); }
  if ($("#suiteRun")) { $("#suiteRun").disabled = false; $("#suiteRun").innerHTML = "▶ Run suite"; $("#suiteExport").disabled = !S.suite; }
  renderSuite();
  renderSidebar();
}

/* ============================================================ UPLINK */
const REGIONS = ["https://guardrails.us.quilr.ai", "https://guardrails.eu.quilr.ai", "https://guardrails.in.quilr.ai", "https://guardrails.quilr.ai",
  "https://guardrails-usa-1.quilr.ai", "https://guardrails-usa-2.quilr.ai", "https://guardrails-europe-1.quilr.ai", "https://guardrails-india-1.quilr.ai",
  "https://guardrails-india-2.quilr.ai", "https://guardrails-jp-1.quilr.ai"];

function viewUplink(main) {
  document.documentElement.style.setProperty("--accent", "#ffb020");
  const st = S.settings || {};
  const keyField = (id, label, set, preview, ph) => `<label class="f full">${label} ${set ? `<span class="chip ok">stored · ${esc(preview)}</span>` : `<span class="chip bad">not set</span>`}
    <input id="${id}" type="password" placeholder="${set ? "leave blank to keep the stored key" : ph}" autocomplete="off" />
    ${set ? `<span class="dim" style="font-size:11px;cursor:pointer" data-clear="${id}">✕ clear stored key</span>` : ""}</label>`;
  main.innerHTML = `<div class="view" style="--accent:#ffb020"><div class="kicker">QUILR CONNECT</div><h1 class="title">☁ Quilr AI tenant &amp; tunnels</h1>
    <p class="lead">Every mission goes through <b>your Quilr AI LLM Gateway</b>. Quilr AI reaches the lab model nodes through Cloudflare tunnels. Register them as providers, create the two lab apps, configure each lab's baseline and paste the app keys here.</p>
    <div class="hero" style="grid-template-columns:1fr 1fr;margin-top:18px">
      <div class="panel pad"><div class="panel-title">Quilr AI connection</div>
        <div class="form-grid">
          <label class="f full">Gateway region (base URL)<select id="upBase">${REGIONS.map(r => `<option ${r === st.quilr_base_url ? "selected" : ""}>${r}</option>`).join("")}${REGIONS.includes(st.quilr_base_url) ? "" : `<option selected>${esc(st.quilr_base_url)}</option>`}</select></label>
          ${keyField("upKey", "Core app key · gateway-labs-core", st.quilr_api_key_set, st.quilr_api_key_preview, "sk-quilr-…")}
          ${keyField("upKeyP", "Protect app key · gateway-labs-protect (hallucination + Guardian)", st.quilr_api_key_protect_set, st.quilr_api_key_protect_preview, "optional — falls back to the core key")}
          <label class="f full">Model name map (lab name → model name in your Quilr AI app, only if you renamed them)<textarea class="code" id="upMap" rows="4">${esc(JSON.stringify(st.model_map || {}, null, 2))}</textarea></label>
        </div>
        <div class="row" style="margin-top:12px"><button class="btn primary" id="upSave">Save</button><button class="btn" id="upTest">Test connection</button></div>
        <div id="upMsg" style="margin-top:10px"></div>
        <div class="dim" style="font-size:11px;margin-top:10px">Keys are stored only in the agent container's volume (file mode 600) and are never sent to the browser.</div>
      </div>
      <div class="panel pad"><div class="panel-title">Set up Quilr AI for the lab</div><ol class="steps-list" id="regSteps"></ol></div>
    </div>
    <div class="panel-title" style="margin-top:22px">Lab setup status</div>
    <div class="panel pad"><div class="checklist">${S.labs.map(l => `<label><input type="checkbox" data-lab="${l.id}" ${st.setup_done?.[l.id] ? "checked" : ""}/> <span><b>${l.icon} ${esc(l.title)}</b> <span class="chip ${l.app === "protect" ? "warn" : "info"}">${l.app} app</span> <span class="dim">${esc(l.tagline)}</span></span></label>`).join("")}</div></div>
    <div class="panel-title" style="margin-top:22px">Cloudflare tunnels</div><div class="tunnels" id="tunnels"></div>
    <div class="panel pad" style="margin-top:18px"><div class="panel-title">Client snippets</div><div id="snips"></div></div>
  </div>`;
  renderTunnels();
  $$("[data-lab]").forEach(c => c.onchange = async () => {
    S.settings = await api("/api/settings", { method: "PUT", body: { setup_done: { ...(S.settings.setup_done || {}), [c.dataset.lab]: c.checked } } });
  });
  $$("[data-clear]").forEach(x => x.onclick = async () => {
    const k = x.dataset.clear === "upKey" ? "quilr_api_key" : "quilr_api_key_protect";
    S.settings = await api("/api/settings", { method: "PUT", body: { ["clear_" + k]: true } });
    toast("Key cleared", "ok"); renderTarget(); viewUplink(main);
  });
  $("#upSave").onclick = async () => {
    let map;
    try { map = JSON.parse($("#upMap").value || "{}"); } catch { return toast("Model map is not valid JSON", "bad"); }
    S.settings = await api("/api/settings", { method: "PUT", body: { quilr_base_url: $("#upBase").value, quilr_api_key: $("#upKey").value.trim() || undefined,
      quilr_api_key_protect: $("#upKeyP").value.trim() || undefined, model_map: map } });
    toast("Quilr AI settings saved", "ok"); await refreshStatus(); viewUplink(main);
  };
  $("#upTest").onclick = async () => {
    $("#upMsg").innerHTML = `<span class="spin" style="display:inline-block"></span>`;
    const r = await api("/api/live/test", { method: "POST", allowError: true });
    const line = (name, x) => !x ? "" : x.ok ? `<div class="val-item o">✓ ${name}: HTTP ${x.status} · ${x.ms} ms · ${x.models.length} models: ${esc(x.models.slice(0, 8).join(", "))}</div>` :
      `<div class="val-item e">✕ ${name}: ${esc(x.status || "")} ${esc(x.error || JSON.stringify(x.body || {}).slice(0, 200))}</div>`;
    $("#upMsg").innerHTML = `<div class="val-list">${line("core app", r?.core || r)}${line("protect app", r?.protect)}</div>`;
    refreshStatus();
  };
}

function renderTunnels() {
  const el = $("#tunnels");
  if (!el) return;
  const t = S.status?.tunnels || {};
  const sv = S.status?.services || {};
  const desc = { frontend: "This UI", agent: "Agent API (/api)", "model-alpha": "alpha_primary · aurora-large · aurora-mini", "model-beta": "beta_primary · nebula-pro · nebula-code", "model-gamma": "gamma_local · halo-7b (hallucination-prone)" };
  el.innerHTML = Object.keys(t).length ? Object.entries(t).map(([k, url]) => `<div class="panel tunnel"><div class="tn"><span>${esc(k.toUpperCase())}</span><span class="sdot ${url ? "ok" : "bad"}"><i></i></span></div>
    <div class="dim" style="font-size:11.5px;margin-top:4px">${esc(desc[k] || "")} ${sv[k]?.ok === false ? `<span class="chip bad">service down</span>` : ""}</div>
    <div class="tu ${url ? "" : "none"}">${url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(url)}</a>` : "establishing… (check tunnel container logs)"}</div>
    ${url ? `<button class="btn sm ghost" style="margin-top:10px" onclick="navigator.clipboard.writeText('${esc(url)}${k.startsWith("model") ? "/v1" : ""}');toast('Copied')">Copy${k.startsWith("model") ? " provider URL" : ""}</button>` : ""}</div>`).join("") :
    `<div class="dim">No tunnels configured (TUNNELS env is empty).</div>`;
  const reg = $("#regSteps");
  if (reg) {
    const provs = providerList();
    reg.innerHTML = `<li>Run <span class="mono">./lab.sh providers</span> to print the provider URLs and the model key (<span class="mono">MODEL_API_KEY</span> in .env).</li>
      <li>In Quilr AI, add three <b>OpenAI-compatible</b> providers:<br>${provs.map(p => `<span class="mono" style="font-size:11px"><b>${esc(p.label)}</b> → <span style="color:var(--cyan)">${t[p.node] ? esc(t[p.node]) + "/v1" : "(tunnel pending)"}</span> · ${esc(p.models.join(", "))}</span>`).join("<br>")}</li>
      <li>Create app <b>gateway-labs-core</b> with all three providers. Keep <b>Guardian</b> and <b>hallucination protection</b> off on it.</li>
      <li>Create app <b>gateway-labs-protect</b> with the same providers, hallucination protection <b>Block @ 0.8</b> and the Guardian agent on.</li>
      <li>Configure each lab's <b>Baseline values</b> (the Quilr AI setup panel on every lab page, or the Management API payloads for routing).</li>
      <li>Create a key for each app, paste them on the left and click <b>Test connection</b>.</li>
      <li class="dim">Quick-tunnel URLs change when the tunnels restart. Update the providers in Quilr AI if they do.</li>`;
  }
  const sn = $("#snips");
  if (sn) {
    const qb = S.settings?.quilr_base_url || "https://guardrails.us.quilr.ai";
    const blk = (title, code) => `<div class="dim mono" style="font-size:10.5px;margin:12px 0 6px;letter-spacing:.1em">${title}</div><div class="code-block"><pre>${esc(code)}</pre></div>`;
    sn.innerHTML = blk("CURL · QUILR AI", `curl ${qb}/openai_compatible/v1/chat/completions \\
  -H "Authorization: Bearer $QUILR_API_KEY" -H "Content-Type: application/json" \\
  -H "x-quilr-agent-id: support-bot" \\
  -d '{"model":"auto","messages":[{"role":"user","content":"I was charged twice, refund please"}]}' -i`) +
      blk("PYTHON · QUILR AI", `from openai import OpenAI
client = OpenAI(base_url="${qb}/openai_compatible/v1", api_key="sk-quilr-...")
r = client.chat.completions.with_raw_response.create(
    model="smart", messages=[{"role": "user", "content": "hello"}],
    extra_headers={"x-quilr-agent-id": "support-bot", "x-conversation-id": "demo-1"})
print(r.headers.get("x-quilr-served-model"), r.parse().choices[0].message.content)`);
  }
}

/* ============================================================ background */
(function bg() {
  const c = $("#bg"), ctx = c.getContext("2d");
  let W, H, pts;
  const init = () => {
    W = c.width = innerWidth * devicePixelRatio; H = c.height = innerHeight * devicePixelRatio;
    c.style.width = innerWidth + "px"; c.style.height = innerHeight + "px";
    pts = Array.from({ length: 70 }, () => ({ x: Math.random() * W, y: Math.random() * H, vx: (Math.random() - .5) * .25, vy: (Math.random() - .5) * .25, r: Math.random() * 1.6 + .4 }));
  };
  init(); addEventListener("resize", init);
  const tick = () => {
    ctx.clearRect(0, 0, W, H);
    const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#00f0ff";
    for (const p of pts) {
      p.x += p.vx; p.y += p.vy;
      if (p.x < 0 || p.x > W) p.vx *= -1;
      if (p.y < 0 || p.y > H) p.vy *= -1;
      ctx.beginPath(); ctx.arc(p.x, p.y, p.r * devicePixelRatio, 0, 6.28); ctx.fillStyle = "rgba(160,220,255,.55)"; ctx.fill();
    }
    ctx.strokeStyle = accent; ctx.lineWidth = .6 * devicePixelRatio;
    const maxD = 140 * devicePixelRatio;
    for (let i = 0; i < pts.length; i++) for (let j = i + 1; j < pts.length; j++) {
      const dx = pts[i].x - pts[j].x, dy = pts[i].y - pts[j].y, d = Math.hypot(dx, dy);
      if (d < maxD) { ctx.globalAlpha = (1 - d / maxD) * .18; ctx.beginPath(); ctx.moveTo(pts[i].x, pts[i].y); ctx.lineTo(pts[j].x, pts[j].y); ctx.stroke(); }
    }
    ctx.globalAlpha = 1;
    requestAnimationFrame(tick);
  };
  tick();
})();

boot();
