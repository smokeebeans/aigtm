/* AIGTM: one connected GTM workflow UI. Plain JS, no build step. */
"use strict";

const S = { me: null, page: "dashboard", arg: null, draft: null, meta: null, jobs: {}, filters: {}, cache: {}, country: null, countries: [] };
const root = document.getElementById("root");

// Cookie / storage consent: only the session cookie and this choice are essential. Display preferences are stored only if allowed.
function cookieChoice() { try { return localStorage.getItem("aigtm_cookie_choice"); } catch (e) { return null; } }
const prefsAllowed = () => cookieChoice() === "all";
function setPref(k, v) { if (!prefsAllowed()) return; try { localStorage.setItem(k, v); } catch (e) { /* storage blocked */ } }
function setCookieChoice(v) {
  try { localStorage.setItem("aigtm_cookie_choice", v); if (v !== "all") Object.keys(localStorage).filter((k) => k === "aigtm_theme" || k.startsWith("aigtm_country_")).forEach((k) => localStorage.removeItem(k)); } catch (e) { /* ignore */ }
  const b = document.getElementById("cookiebar"); if (b) b.remove();
}
function cookieBanner() {
  if (cookieChoice() || document.getElementById("cookiebar")) return;
  const d = document.createElement("div"); d.id = "cookiebar";
  d.style.cssText = "position:fixed;left:12px;right:12px;bottom:12px;z-index:60;max-width:720px;margin:0 auto;background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:12px;padding:12px 14px;box-shadow:0 8px 30px rgba(0,0,0,.18);font-size:13px";
  d.innerHTML = `<b>Cookies and storage</b><div class="muted" style="margin:4px 0 8px">We use one essential sign-in cookie. With your permission we also remember display preferences (theme and selected market) in your browser. No advertising or analytics. <a href="/legal/cookies" target="_blank" rel="noopener">Cookie Policy</a></div>
    <div class="row"><button class="btn sm primary" data-act="cookieall">Allow preferences</button><button class="btn sm" data-act="cookieess">Essential only</button></div>`;
  document.body.appendChild(d);
}
const legalLinks = () => `<a href="/legal/privacy" target="_blank" rel="noopener">Privacy</a> · <a href="/legal/terms" target="_blank" rel="noopener">Terms</a> · <a href="/legal/cookies" target="_blank" rel="noopener">Cookies</a> · <a href="#" data-act="cookieprefs">Cookie preferences</a>`;

// Theme: "system" follows the OS; "light" / "dark" are remembered per browser (only if preferences are allowed).
function getTheme() { if (S && S.themeNow) return S.themeNow; try { return localStorage.getItem("aigtm_theme") || "system"; } catch (e) { return "system"; } }
function isDark() { const t = getTheme(); return t === "dark" || (t === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches); }
function applyTheme(t) {
  if (t === "system") document.documentElement.removeAttribute("data-theme"); else document.documentElement.setAttribute("data-theme", t);
}
function toggleTheme() {
  const next = isDark() ? "light" : "dark";
  S.themeNow = next; setPref("aigtm_theme", next);
  applyTheme(next);
  document.querySelectorAll("[data-act='theme']").forEach((b) => { b.textContent = themeIcon(); b.title = themeTitle(); });
}
const themeIcon = () => (isDark() ? "☀️" : "🌙");
const themeTitle = () => (isDark() ? "Switch to light mode" : "Switch to dark mode");
applyTheme(getTheme());

// ------------------------------------------------------------ utilities
const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtDate = (ts) => (ts ? new Date(ts * 1000).toISOString().slice(0, 10) : "date unknown");
const ago = (ts) => {
  if (!ts) return "never";
  const d = (Date.now() / 1000 - ts) / 86400;
  if (d < 1 / 24) return Math.max(1, Math.round(d * 1440)) + " min ago";
  if (d < 1) return Math.round(d * 24) + " h ago";
  return Math.round(d) + " d ago";
};
const ext = (url, label) => url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label || url)} ↗</a>` : '<span class="faint">no link</span>';
const lines = (a) => (a || []).join("\n");
const can = (p) => !!(S.me && S.me.tenant && S.me.tenant.perms.includes(p));
// Dashboard scope: only companies headquartered in the US or Europe. Replace with a headquarters field when available.
const HQ_US_EUROPE = new Set(["abb", "knauf", "vesuvius", "micron", "shield ai"]);  // large global firms (Amazon, Nvidia, Oracle, Gartner, Blackstone, J.P. Morgan) removed
const inRegion = (name) => HQ_US_EUROPE.has((name || "").trim().toLowerCase());
const roleLabel = (r) => ({ economic_buyer: "Economic buyer", decision_owner: "Decision owner", influencer: "Influencer", approver: "Approver", gatekeeper: "Gatekeeper" }[r] || r || "—");

async function api(path, opts = {}) {
  const o = { method: opts.method || "GET", credentials: "same-origin", headers: { "x-aigtm": "1" } };
  if (opts.body !== undefined) { o.headers["content-type"] = "application/json"; o.body = JSON.stringify(opts.body); }
  const r = await fetch(path, o);
  if (o.method !== "GET") {
    // Every change the server made is journaled under one action; the toast offers to undo it.
    const id = r.headers.get("x-undo-batch");
    const dec = (k) => { try { return decodeURIComponent(r.headers.get(k) || ""); } catch (e) { return ""; } };
    S.pendingUndo = id ? { id, reversible: r.headers.get("x-undo-reversible") === "1", note: dec("x-undo-note"), label: dec("x-undo-label") } : null;
  }
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  if (r.status === 401) { S.me = null; render(); throw new Error("Please sign in"); }
  if (!r.ok) throw new Error((data && data.detail) || ("Request failed (" + r.status + ")"));
  return data;
}
const post = (p, b) => api(p, { method: "POST", body: b || {} });
const patch = (p, b) => api(p, { method: "PATCH", body: b });

let toastTimer;
function toast(msg, err) {
  let t = document.querySelector(".toast");
  if (!t) { t = document.createElement("div"); document.body.appendChild(t); }
  const u = err ? null : S.pendingUndo; S.pendingUndo = null;
  t.className = "toast" + (err ? " err" : ""); t.textContent = msg;
  if (u) {
    const redo = u.label.startsWith("Undid:");
    t.innerHTML = `<div>${esc(msg)}</div><div class="row" style="margin-top:6px;gap:8px">${u.reversible
      ? `<button class="btn sm" data-act="undobatch" data-id="${u.id}" data-label="${esc(u.label)}">${redo ? "↷ Redo" : "↶ Undo"}</button>`
      : ""}${u.note ? `<span class="small">${esc(u.note)}</span>` : ""}</div>`;
  }
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.remove(), err ? 6000 : (u ? 12000 : 3000));
}
async function guard(fn) { try { return await fn(); } catch (e) { toast(e.message, true); } }

function modal(html, onMount) {
  closeModal();
  const bg = document.createElement("div");
  bg.className = "modal-bg";
  bg.innerHTML = `<div class="modal">${html}</div>`;
  bg.addEventListener("click", (e) => { if (e.target === bg) closeModal(); });
  document.body.appendChild(bg);
  if (onMount) onMount(bg);
}
function closeModal() { const m = document.querySelector(".modal-bg"); if (m) m.remove(); }

// pills
const P = (cls, txt) => `<span class="pill ${cls}">${esc(txt)}</span>`;
const confPill = (c) => P({ "Verified": "ok", "Strongly supported": "ok", "Partially verified": "warn", "Unverified": "bad", "Conflicting evidence": "bad" }[c] || "", c === "Unverified" ? "Pending check" : (c || "Not scored"));
const tierPill = (t) => P({ Hot: "hot", High: "acc", Medium: "warn", Nurture: "" }[t] || "line", t || "Unscored");
const strengthPill = (s) => P({ Strong: "ok", Medium: "warn", Weak: "" }[s] || "", s || "");
const oppPill = (s) => P({ "Strong opportunity": "ok", Possible: "warn", Watch: "info", "Not relevant": "" }[s] || "", s);
const bandPill = (b) => P({ High: "ok", Medium: "warn", Low: "" }[b] || "line", (b || "—") + " confidence");
const stagePill = (s) => P({ New: "line", Engaged: "info", Qualified: "acc", "Sales-ready": "ok", Nurture: "warn", Disqualified: "bad" }[s] || "", s);

// ------------------------------------------------------------ jobs
function startJob(promise, label, after) {
  return guard(async () => {
    const r = await promise;
    S.jobs[r.job_id] = { label, status: "running", progress: "Starting" };
    renderTop();
    const tick = async () => {
      let j;
      try { j = await api("/api/jobs/" + r.job_id); } catch (e) { return; }
      S.jobs[r.job_id] = { label, status: j.status, progress: j.progress };
      renderTop();
      if (j.status === "running") return setTimeout(tick, 1500);
      delete S.jobs[r.job_id];
      renderTop();
      if (j.status === "done") {
        if (j.result && j.result.ai_fallback) toast(label + " used rule-based mode because the AI call failed: " + j.result.ai_fallback, true);
        else toast(label + " finished" + summarize(j.result));
        if (after) after(j.result); else route();
      }
      else toast(label + " failed: " + (j.error || "unknown error"), true);
    };
    setTimeout(tick, 1000);
  });
}
function summarize(r) {
  if (!r) return "";
  if (r.new_signals !== undefined) return `: ${r.new_signals} new signals from ${r.fetched} items, ${r.opportunities} opportunities` + (r.errors && r.errors.length ? ` (${r.errors.length} source errors)` : "");
  if (r.contacts_found !== undefined) return `: ${r.fields} fields, ${r.contacts_found} people found on the site`;
  return "";
}

// ------------------------------------------------------------ routing
// Sidebar follows the two flows: 02 Fund & custody signals and 03 Personalized relationship activation.
// Other pages stay reachable by direct link; they are only hidden from the menu.
const NAV = [
  ["AIGTM dashboard", [["framework", "Summary", "◎"], ["framework/1", "New Global Fund & India Custody", 1],
    ["framework/2", "Client Nurture & Relationships", 2], ["framework/3", "India Trust & Fund Formation", 3],
    ["framework/4", "Broad Reach: 500–1,000 Funds", 4], ["framework/5", "Senior Movement Intelligence", 5],
    ["framework/6", "Bulk & Block Deal Intelligence", 6]]],
];

window.addEventListener("hashchange", route);
// Phone menu: close the sidebar after choosing a page, or when tapping outside it.
window.addEventListener("hashchange", () => { const side = document.getElementById("side"); if (side) side.classList.remove("open"); });
document.addEventListener("click", (e) => {
  const side = document.getElementById("side");
  if (side && side.classList.contains("open") && !side.contains(e.target) && !e.target.closest(".menu-btn")) side.classList.remove("open");
});

// Live updates: pages showing RM responses and stats refresh every 15 seconds while visible,
// unless you are typing or a dialog is open.
const LIVE_PAGES = new Set(["dashboard", "inbox", "tracker", "leads", "handover", "review", "approvals", "allocation"]);
setInterval(() => {
  if (!S.me || !S.me.tenant || document.hidden || !LIVE_PAGES.has(S.page) || document.querySelector(".modal-bg")) return;
  const a = document.activeElement;
  if (a && /INPUT|TEXTAREA|SELECT/.test(a.tagName)) return;
  const y = window.scrollY;
  S.liveRefresh = true;
  render().then(() => { window.scrollTo(0, y); S.liveRefresh = false; });
}, 15000);
function route() {
  const h = (location.hash || "#/dashboard").slice(2).split("/");
  S.page = h[0] || "framework"; S.arg = h[1] || null;
  render();
}

async function boot() {
  try { S.me = await api("/api/me"); } catch (e) { S.me = null; }
  route();
  cookieBanner();
  consentGate();
}
// Terms & Privacy acceptance: required once per policy version, recorded with a timestamp.
function consentGate() {
  if (!S.me || !(S.me.consents_needed || []).length || document.getElementById("consentm")) return;
  modal(`<div id="consentm"><h2>Before you continue</h2><p class="small muted">Please read and accept our policies (version ${esc(S.me.policy_version || "")}). Your acceptance is recorded.</p>
    <form id="mcf" class="stack">
      <label class="row small" style="font-weight:500"><input type="checkbox" style="width:auto" required> I accept the <a href="/legal/terms" target="_blank" rel="noopener">Terms &amp; Conditions</a></label>
      <label class="row small" style="font-weight:500"><input type="checkbox" style="width:auto" required> I have read the <a href="/legal/privacy" target="_blank" rel="noopener">Privacy Policy</a></label>
      <div class="row"><button class="btn primary">Accept and continue</button><button type="button" class="btn" data-act="logout">Sign out</button></div></form></div>`,
    (m) => { m.querySelector("#mcf").onsubmit = (e) => { e.preventDefault(); guard(async () => { await post("/api/consent", { docs: S.me.consents_needed }); S.me = await api("/api/me"); closeModal(); toast("Thank you"); }); }; });
}

async function loadCountries() {
  try {
    const r = await api("/api/countries");
    const first = S.countriesFor !== S.me.tenant.id;
    S.countries = r.countries; S.countriesFor = S.me.tenant.id; S.countriesAt = Date.now();
    if (!first && S.country !== null) return;  // periodic refresh: keep the market the user picked
    let saved = null;
    try { saved = localStorage.getItem("aigtm_country_" + S.me.tenant.id); } catch (e) { saved = null; }
    S.country = "";  // market selector removed: every page shows all countries, filtered to US and Europe where relevant
  } catch (e) { S.countries = []; if (S.country === null) S.country = ""; }
}
async function render() {
  if (!S.me) return renderAuth();
  if (!S.me.tenant) return renderNoWorkspace();
  if (!root.querySelector(".app")) {
    root.innerHTML = `<div class="app"><aside class="side dark" id="side"></aside><div class="main"><div class="top" id="top"></div><div class="content" id="page"></div></div></div>`;
  }
  if (S.country === null || S.countriesFor !== S.me.tenant.id || Date.now() - (S.countriesAt || 0) > 60000) await loadCountries();
  renderSide(); renderTop();
  const page = document.getElementById("page");
  const name = S.page, fn = PAGES[name] || PAGES.dashboard;
  const token = (S.renderToken = (S.renderToken || 0) + 1);  // only the latest render may write the page
  if (!S.liveRefresh) page.innerHTML = `<div class="muted row"><span class="spin"></span> Loading…</div>`;
  let html;
  try { html = await fn(); } catch (e) { html = `<div class="card empty"><b>Could not load this page</b>${esc(e.message)}</div>`; }
  if (token !== S.renderToken) return;
  page.innerHTML = html;
  if (AFTER[name] && !html.startsWith('<div class="card empty"><b>Could not load')) AFTER[name]();
  if (!S.liveRefresh) window.scrollTo(0, 0);
}

function renderSide() {
  const side = document.getElementById("side");
  side.innerHTML = `<a class="brand" href="#/dashboard" style="text-decoration:none"><img class="wordmark" src="/static/evolvworks-logo.png" alt="EvolvWorks"><span class="product">AI GTM Platform</span></a>` +
    NAV.map(([g, items]) => `<div class="nav-group">${g}</div><nav class="nav">` + items.map(([k, label, n]) =>
      `<a href="#/${k}" class="${(k.includes("/") ? (S.page + "/" + S.arg) === k : S.page === k || (k === "accounts" && S.page === "account")) ? "on" : ""}"><span class="num">${n}</span>${label}</a>`).join("") + "</nav>").join("") +
    `<div class="nav-group">Account</div><div class="small muted" style="padding:0 8px"><b style="color:var(--text)">${esc(S.me.user.name || "")}</b><br>${esc(S.me.user.email)}<br>Role: <b>${esc(S.me.tenant.role)}</b> · <a href="#" data-act="profile">Edit profile</a><br><a href="#/governance">⚙ Settings &amp; governance</a></div>
     <div style="padding:8px"><button class="btn sm" data-act="logout">Sign out</button></div>
     <div class="small faint" style="padding:0 8px 12px;line-height:1.7">${legalLinks()}</div>`;
}

function renderTop() {
  const top = document.getElementById("top");
  if (!top) return;
  const jobs = Object.values(S.jobs);
  top.innerHTML = `
    <button class="btn sm menu-btn" data-act="menu">☰</button>
    <select id="ws" style="width:auto;max-width:280px" title="Client workspace">
      ${S.me.workspaces.map((w) => `<option value="${w.tenant_id}" ${w.tenant_id === S.me.tenant.id ? "selected" : ""}>${esc(w.name)}</option>`).join("")}
      <option value="__new">+ New client workspace…</option>
    </select>
    <span class="grow"></span>
    ${jobs.map((j) => `<span class="job"><span class="spin"></span>${esc(j.label)}: ${esc(j.progress || "")}</span>`).join("")}
    ${!S.me.ai.claude && !S.me.ai.openai ? `<span class="pill ok" title="Agents are running"><svg class="agent-icon" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="3" fill="currentColor"/><circle cx="6" cy="1.5" r="1.2" fill="currentColor"/><circle cx="6" cy="10.5" r="1.2" fill="currentColor"/><circle cx="1.5" cy="6" r="1.2" fill="currentColor"/><circle cx="10.5" cy="6" r="1.2" fill="currentColor"/></svg>&nbsp;Agents is active</span>` : `<span class="pill ok" title="AI provider: ${S.me.ai.claude ? "Claude" : ""}${S.me.ai.claude && S.me.ai.openai ? " + " : ""}${S.me.ai.openai ? "OpenAI" : ""}"><span class="live-dot"></span>&nbsp;Agent is Active</span>`}
    <button class="btn sm" data-act="theme" title="${themeTitle()}" aria-label="Toggle dark mode">${themeIcon()}</button>
    ${can("write") ? `<button class="btn primary" data-act="scan" ${jobs.some((j) => j.label === "Live scan") ? "disabled" : ""}>Scan now</button>` : ""}`;
  top.querySelector("#ws").onchange = (e) => switchWs(e.target.value);
}

async function switchWs(id) {
  if (id === "__new") {
    const name = prompt("Client workspace name (for example, the client's company name):");
    if (!name) return renderTop();
    await guard(async () => { await post("/api/workspaces", { name }); });
  } else {
    await guard(() => post("/api/workspaces/switch", { tenant_id: id }));
  }
  S.me = await api("/api/me"); S.cache = {}; S.country = null;
  location.hash = id === "__new" ? "#/setup" : "#/dashboard";
  render();
}

// ------------------------------------------------------------ auth
function renderAuth(mode) {
  mode = mode || "login";
  root.innerHTML = `<div class="auth"><div class="card">
    <div class="row between"><img class="wordmark" src="/static/evolvworks-logo.png" alt="EvolvWorks"><button class="btn sm" data-act="theme" title="${themeTitle()}" aria-label="Toggle dark mode" style="margin-bottom:14px">${themeIcon()}</button></div>
    <h1>${mode === "login" ? "Sign in" : "Create your account"}</h1>
    <p class="muted">Signals → opportunities → accounts → decision makers → outreach → handover, with live evidence.</p>
    <form id="authf" class="stack" style="margin-top:14px">
      ${mode === "register" ? `<div><label>Your name</label><input name="name" required></div><div><label>Company / workspace name</label><input name="workspace_name" required></div>` : ""}
      <div><label>Email</label><input name="email" type="email" autocomplete="username" required></div>
      <div><label>Password</label><input name="password" type="password" autocomplete="${mode === "login" ? "current-password" : "new-password"}" minlength="${mode === "login" ? 1 : 10}" required>${mode === "register" ? '<div class="hint">At least 10 characters, with upper and lower case and a number.</div>' : ""}</div>
      ${mode === "register" ? `<label class="row small" style="font-weight:500"><input type="checkbox" name="accept_terms" value="1" style="width:auto" required> I accept the <a href="/legal/terms" target="_blank" rel="noopener">Terms</a> and have read the <a href="/legal/privacy" target="_blank" rel="noopener">Privacy Policy</a></label>` : ""}
      <button class="btn primary" style="width:100%;justify-content:center">${mode === "login" ? "Sign in" : "Create account"}</button>
    </form>
    <p class="small muted" style="margin-top:12px">${mode === "login" ? `New here? <a href="#" id="sw">Create an account</a>` : `Have an account? <a href="#" id="sw">Sign in</a>`}</p>
    <p class="small faint" style="margin-top:8px">${legalLinks()}</p>
  </div></div>`;
  document.getElementById("sw").onclick = (e) => { e.preventDefault(); renderAuth(mode === "login" ? "register" : "login"); };
  document.getElementById("authf").onsubmit = (e) => {
    e.preventDefault();
    const b = Object.fromEntries(new FormData(e.target));
    guard(async () => {
      if (mode === "register") b.accept_terms = !!b.accept_terms;
      await post("/api/auth/" + (mode === "login" ? "login" : "register"), b); S.me = await api("/api/me"); setTimeout(consentGate, 300);
      const target = mode === "login" ? "#/dashboard" : "#/setup";
      if (location.hash === target) route(); else location.hash = target;  // hashchange calls route()
    });
  };
}

function renderNoWorkspace() {
  root.innerHTML = `<div class="auth"><div class="card"><img class="wordmark" src="/static/evolvworks-logo.png" alt="EvolvWorks"><h1>Create a client workspace</h1><p class="muted">Each client gets its own configuration, data and users.</p>
    <form id="wsf" class="stack"><div><label>Workspace name</label><input name="name" required></div><button class="btn primary">Create</button></form></div></div>`;
  document.getElementById("wsf").onsubmit = (e) => { e.preventDefault(); guard(async () => { await post("/api/workspaces", Object.fromEntries(new FormData(e.target))); S.me = await api("/api/me"); location.hash = "#/setup"; render(); }); };
}

// ------------------------------------------------------------ data helpers
const UNSCOPED = new Set(["plan", "list", "activity", "newsletter"]);
const cq = (sep) => (S.country ? `${sep}country=${encodeURIComponent(S.country)}` : "");
async function records(kind, params) {
  params = Object.assign({}, params || {});
  if (S.country && !UNSCOPED.has(kind)) params.country = S.country;
  const q = new URLSearchParams(params).toString();
  return (await api(`/api/records/${kind}${q ? "?" + q : ""}`)).items;
}
async function loadConfig() {
  if (S.keepDraft && S.meta && S.draft) { S.keepDraft = false; return S.meta; }
  S.keepDraft = false;
  S.meta = await api("/api/config"); S.draft = JSON.parse(JSON.stringify(S.meta.config)); return S.meta; }
const head = (title, sub, actions) => `<div class="pagehead"><div class="grow"><h1>${title}</h1><div class="muted">${sub || ""}</div></div><div class="row">${actions || ""}</div></div>`;
const emptyCard = (title, text, action) => `<div class="card empty"><b>${title}</b>${text}${action ? `<div style="margin-top:12px">${action}</div>` : ""}</div>`;

// ------------------------------------------------------------ pages
const PAGES = {}, AFTER = {};

PAGES.dashboard = async () => {
  const [m, cfg, accounts, sigs] = await Promise.all([api("/api/metrics" + cq("?")), api("/api/config"), records("account", { limit: 500 }), records("signal", { limit: 8 })]);
  const top = accounts.filter((a) => a.score && inRegion(a.name)).sort((a, b) => b.score.total - a.score.total).slice(0, 8);
  const done = cfg.completeness.filter((c) => c.done).length;
  const t = m.targets || {};
  const qualified = m.funnel.find((f) => f.stage === "Qualified").n;
  return head(esc(S.me.tenant.name), `${esc(m.country)} market · connected GTM pipeline · ${m.verified_signals} verified signals · ${m.verified_contacts} verified decision makers`,
    `<a class="btn" href="#/signals">Review signals</a>`) +
    (!S.me.ai.claude && !S.me.ai.openai ? `<div class="banner">Rule-based mode: signals are fetched live with real source links, but classification uses keyword rules and company names are marked as guesses. Add <span class="mono">ANTHROPIC_API_KEY</span> (and optionally <span class="mono">OPENAI_API_KEY</span>) for AI research, opportunity briefs, outreach and handovers.</div>` : "") +
    `<div class="card" style="margin-bottom:12px"><div class="small faint">Program overview · Scope of work &amp; commercial deliverables</div>
      <div class="small" style="margin-top:6px"><b>Delivery model:</b> Signal detection → verification → enrichment → scoring → RM handoff → activation</div></div>
    <div class="card" style="margin-bottom:12px"><h2 style="margin:0 0 6px">Use-case feasibility and delivery priorities</h2>
      <table class="small"><tr><th>Use case</th><th>Feasibility</th><th>Limitation</th></tr>
        <tr><td>1a. Senior exits and moves at funds</td><td>Yes, high</td><td>India interest is inferred, not confirmed</td></tr>
        <tr><td>1b. Global PMs talking about India</td><td>Partly, medium</td><td>Platform rules limit scraping; needs a curated list</td></tr>
        <tr><td>1c. Primary and secondary deals</td><td>Yes, for named deals</td><td>Ordinary market trades are anonymous</td></tr>
        <tr><td>2a. New India-focus funds at regulators</td><td>Partly, medium to high</td><td>Strategy often not disclosed until after launch</td></tr>
        <tr><td>2b. India trust formations before the fund</td><td>Proxy only</td><td>No central trust registry; do not present as confirmed</td></tr>
        <tr><td>3. KDM persona and outreach plan</td><td>Yes, high</td><td>Public data only; GDPR care in EU and UK</td></tr></table>
      <div class="small" style="margin-top:8px"><b>Deliver now:</b> 1a, 1c, 2a and 3. <b>Pilot:</b> 1b, with a curated watchlist of portfolio managers. <b>Proxy only:</b> 2b.</div>
      <div class="small faint" style="margin-top:6px">Sovereign funds can be market intelligence rather than direct targets. Compliance: validate prospect information before external engagement; gifts and introductions follow Kotak's internal approval and conduct policies; separate verified facts from inferred interests.</div></div>
    <div class="card" style="margin-bottom:12px"><div class="small faint">Prospect brief · September 2026 · professional signals only</div>
      <h2 style="margin:4px 0 6px">Sachee Trivedi</h2>
      <p class="small muted" style="margin:0 0 8px">Founder &amp; CIO, Trident Capital Investments (Luxembourg). Board member, Paytm and the Indian Business Chamber of Luxembourg. Objective: turn public professional signals into relationship-building opportunities aligned with Kotak Wholesale Banking.</p>
      <table class="small"><tr><th>Signal (public, professional)</th><th>What Kotak can offer</th><th>Why it works</th></tr>
        <tr><td>Stated fundraising need</td><td>2–3 warm introductions to relevant Kotak family offices or wealth clients</td><td>Addresses a stated professional need</td></tr>
        <tr><td>New board roles (Paytm, Luxembourg Chamber)</td><td>Invite to moderate or join a Kotak investor fireside chat</td><td>Connects her board profile to Kotak's investor network</td></tr>
        <tr><td>Media visibility (Moneycontrol and financial media)</td><td>A concise investor brief referencing 2–3 points from her recent appearances</td><td>Based on her actual public views</td></tr>
        <tr><td>India AI and digital infrastructure interest</td><td>Tailored Kotak research pack on India's AI and digital infrastructure</td><td>Matches her India professional interest</td></tr>
        <tr><td>Investment orientation (long-term, value)</td><td>Kotak Institutional Equities 3-month research access for her sectors</td><td>Supports her ongoing investment work</td></tr>
        <tr><td>Founding member, 100 Women in Finance</td><td>Sponsorship or a guest talk for students on women in finance</td><td>Matches her professional mentoring interests</td></tr></table>
      <div class="small" style="margin-top:8px"><b>Strongest move:</b> invite her to speak at a Kotak investor dinner on "India: Structural Growth, Cyclical Market" (Luxembourg, London or Mumbai).</div>
      <div class="small faint" style="margin-top:6px">Validate all information before external engagement. Gifts, introductions and invitations follow Kotak's internal compliance and approval policies. Personal interests are deliberately not recorded here.</div></div>
    <div class="grid g2" style="margin-bottom:14px">
      <div class="card"><div class="small faint">02 · Fund &amp; custody signals</div><h2 style="margin:4px 0 6px">New global fund &amp; India custody intelligence</h2>
        <p class="small muted" style="margin:0 0 8px">Identify and qualify new funds and India custody opportunities for timely RM engagement.</p>
        <ol class="small" style="margin:0 0 8px;padding-left:18px"><li>Spot fund signals — find new funds and India custody opportunities.</li><li>Verify opportunities — check sources, entities and events.</li><li>Enrich fund profiles — add strategy, India relevance and key contacts.</li><li>Route to RMs — score leads and suggest next steps.</li></ol>
        <div class="small"><b>RM outcome:</b> a sourced, scored opportunity with a clear RM owner and recommended next action.</div></div>
      <div class="card"><div class="small faint">03 · Personalized relationship activation</div><h2 style="margin:4px 0 6px">Client nurture &amp; persona-based relationship building</h2>
        <p class="small muted" style="margin:0 0 8px">Turn public prospect signals into relevant touchpoints and practical RM follow-up.</p>
        <ol class="small" style="margin:0 0 8px;padding-left:18px"><li>Detect personal signals — public posts, media quotes, board roles, events, interests and stated needs.</li><li>Find relevant touchpoints — make Kotak's outreach personal and timely.</li><li>Prepare RM brief — rank sourced signals, contacts and matched touchpoints by priority.</li><li>Enable warm outreach — introductions, fireside chats or research packs for RM follow-up.</li></ol>
        <div class="small"><b>RM outcome:</b> a relationship brief that helps RMs open conversations cold outreach may not.</div></div>
    </div>
    <div class="flow" style="margin-bottom:14px">${m.funnel.map((f) => `<div class="step"><div class="v">${f.n}</div><div class="l">${esc(f.stage)}</div></div>`).join('<div class="faint" style="align-self:center">›</div>')}</div>
    <div class="grid g4" style="margin-bottom:12px">
      <div class="card kpi"><div class="l">Hot + High accounts</div><div class="v">${(m.tiers.Hot || 0) + (m.tiers.High || 0)}</div><div class="small faint">${m.tiers.Hot || 0} Hot · ${m.tiers.High || 0} High · ${m.tiers.Medium || 0} Medium</div></div>
      <div class="card kpi"><div class="l">Qualified leads vs target</div><div class="v">${qualified}<span class="faint" style="font-size:15px"> / ${t.qualified_leads || "—"}</span></div><div class="bar"><i style="width:${t.qualified_leads ? Math.min(100, 100 * qualified / t.qualified_leads) : 0}%"></i></div></div>
      <div class="card kpi"><div class="l">Reply rate</div><div class="v">${m.reply_rate == null ? "—" : m.reply_rate + "%"}</div><div class="small faint">replies ÷ messages sent</div></div>
      <div class="card kpi"><div class="l">AI calls this month</div><div class="v">${m.usage.ai_calls || 0}</div><div class="small faint">${m.usage.fetches || 0} source fetches</div></div>
    </div>
    <div class="grid g4" style="margin-bottom:12px">
      <div class="card kpi"><div class="l">Intelligence released to RMs</div><div class="v">${m.rm.released}</div><div class="small faint">${m.rm.awaiting} awaiting a response</div></div>
      <div class="card kpi"><div class="l">RM accepted</div><div class="v" style="color:var(--ok)">${m.rm.actioned}</div><div class="small faint"><a href="#/tracker">Intelligence tracker →</a></div></div>
      <div class="card kpi"><div class="l">On hold · Rejected</div><div class="v">${m.rm.parked} · ${m.rm.rejected}</div><div class="small faint">${m.rm.outreach_evolvworks || 0} EvolvWorks outreach · ${m.rm.outreach_self || 0} RM outreach</div></div>
      <div class="card kpi"><div class="l">RM response rate</div><div class="v">${m.rm.response_rate == null ? "—" : m.rm.response_rate + "%"}</div><div class="small faint">updates live</div></div>
    </div>
    <div class="grid g2">
      <div class="card"><div class="row between"><h2>Priority accounts</h2><a href="#/scoring" class="small">Scoring →</a></div>
        ${top.length ? `<table><tr><th>Account</th><th>Tier</th><th class="num">Score</th><th>Confidence</th></tr>${top.map((a) => `<tr class="click" data-go="#/account/${a.id}"><td><b>${esc(a.name)}</b></td><td>${tierPill(a.score.tier)}</td><td class="num">${a.score.total}</td><td>${bandPill((a.search_confidence || {}).band)}</td></tr>`).join("")}</table>` : emptyCard("No accounts yet", "Run a live scan to discover accounts from buying signals.")}
      </div>
      <div class="card"><div class="row between"><h2>Latest buying signals</h2><a href="#/signals" class="small">All signals →</a></div>
        ${sigs.length ? sigs.map((s) => `<div style="padding:7px 0;border-bottom:1px solid var(--line)"><div class="row between"><b>${esc(s.company)}</b>${confPill((s.confidence || {}).class)}</div><div class="small">${ext(s.source_url, s.title)}</div><div class="small faint">${esc(s.publisher)} · ${fmtDate(s.published_at)} · ${esc(s.type_label)}</div></div>`).join("") : emptyCard("No signals yet", "Click Scan now.")}
      </div>
      <div class="card"><h2>Signal mix</h2>${Object.entries(m.signals_by_type).sort((a, b) => b[1] - a[1]).map(([k, v]) => {
        const max = Math.max(...Object.values(m.signals_by_type));
        return `<div style="margin:6px 0"><div class="row between small"><span>${esc(k)}</span><span class="num">${v}</span></div><div class="bar"><i style="width:${100 * v / max}%"></i></div></div>`;
      }).join("") || '<p class="muted">No signals yet.</p>'}</div>
      <div class="card"><div class="row between"><h2>Setup</h2><span class="pill ${done === cfg.completeness.length ? "ok" : "warn"}">${done}/${cfg.completeness.length}</span></div>
        ${cfg.completeness.map((c) => `<div class="row small" style="margin:4px 0">${c.done ? "✅" : "⬜️"} ${esc(c.item)}</div>`).join("")}
        <div style="margin-top:8px"><a class="btn sm" href="#/setup">Open client setup</a></div></div>
    </div>`;
};

// ---------- Module 1: setup
PAGES.setup = async () => {
  await loadConfig();
  const d = S.draft, m = S.meta;
  const tab = S.arg || "assistant";
  const tabs = [["assistant", "AI setup assistant"], ["company", "Company & offer"], ["icp", "ICP & personas"], ["channels", "Objectives & channels"], ["signals", "Signals & research"]];
  const ro = can("configure") ? "" : "disabled";
  let body = "";
  if (tab === "assistant") {
    body = `<div class="card"><h2>Describe the client in plain language</h2>
      <p class="muted">The assistant turns this into a structured GTM configuration you can review before saving. It reads the website too.</p>
      <div class="field"><label>Website (optional)</label><input id="as_web" placeholder="https://client.com" value="${esc(d.company.website)}" ${ro}></div>
      <div class="field"><label>What the client sells, to whom, where, and what a good buying signal looks like</label>
      <textarea id="as_text" rows="9" placeholder="Describe what the client sells, to whom, where, and what a good buying signal looks like." ${ro}>${esc(d.setup_brief || describeClient(d))}</textarea>
      <div class="hint">${d.setup_brief ? "Saved description." : "Written from the saved configuration. Edit it and click Save description, or Generate configuration to rebuild the setup from it."}</div></div>
      <div class="row"><button class="btn primary" data-act="assist" ${ro}>Generate configuration</button>${can("configure") ? `<button class="btn" data-act="savebrief">Save description</button>` : ""}</div>
      <div id="as_out" style="margin-top:14px"></div></div>`;
  } else if (tab === "company") {
    body = `<div class="card"><h2>Company</h2><div class="grid g2">
      ${inp("company.name", "Company name", d.company.name)}${inp("company.website", "Website", d.company.website)}</div>
      ${area("company.value_prop", "Value proposition", d.company.value_prop, 3)}
      ${area("company.competitors", "Competitors (one per line)", lines(d.company.competitors), 3, "lines")}</div>
      <div class="card"><div class="row between"><h2>Products and services</h2><button class="btn sm" data-act="addrow" data-path="company.products" data-tpl='{"name":"","description":""}' ${ro}>+ Add</button></div>
      ${d.company.products.map((p, i) => `<div class="grid g3" style="grid-template-columns:1fr 2fr auto;align-items:end">${inp(`company.products.${i}.name`, "Name", p.name)}${inp(`company.products.${i}.description`, "Description", p.description)}<div class="field"><button class="btn sm bad" data-act="delrow" data-path="company.products" data-i="${i}" ${ro}>Remove</button></div></div>`).join("") || '<p class="muted">No products yet.</p>'}</div>`;
  } else if (tab === "icp") {
    body = `<div class="card"><h2>Ideal customer profile</h2><div class="grid g2">
      ${area("icp.industries", "Target industries (one per line)", lines(d.icp.industries), 4, "lines")}
      ${area("icp.regions", "Target regions (one per line)", lines(d.icp.regions), 4, "lines")}
      ${area("icp.countries", "Target countries (one per line)", lines(d.icp.countries), 3, "lines")}
      ${area("icp.exclusions", "Exclusions: companies or patterns to skip (one per line)", lines(d.icp.exclusions), 3, "lines")}
      ${inp("icp.company_size", "Company size", d.icp.company_size)}${inp("icp.revenue", "Revenue range", d.icp.revenue)}</div>
      ${area("icp.description", "ICP description", d.icp.description, 3)}</div>
      <div class="card"><div class="row between"><h2>Buyer personas (buying committee)</h2><button class="btn sm" data-act="addrow" data-path="personas" data-tpl='{"role":"influencer","label":"","titles":[],"concern":"","outreach_rule":""}' ${ro}>+ Add</button></div>
      ${d.personas.map((p, i) => `<div class="grid" style="grid-template-columns:150px 1fr 1fr 1fr auto;align-items:end;gap:8px">
        <div class="field"><label>Role</label><select data-bind="personas.${i}.role" ${ro}>${["economic_buyer", "decision_owner", "influencer", "approver", "gatekeeper"].map((r) => `<option value="${r}" ${p.role === r ? "selected" : ""}>${roleLabel(r)}</option>`).join("")}</select></div>
        ${inp(`personas.${i}.titles`, "Typical titles (comma)", (p.titles || []).join(", "), "csv")}${inp(`personas.${i}.concern`, "Why they matter", p.concern)}${inp(`personas.${i}.outreach_rule`, "Outreach rule", p.outreach_rule)}
        <div class="field"><button class="btn sm bad" data-act="delrow" data-path="personas" data-i="${i}" ${ro}>×</button></div></div>`).join("")}</div>`;
  } else if (tab === "channels") {
    const tg = d.objectives.sales_targets || {};
    body = `<div class="card"><h2>Business objectives and sales targets</h2>${area("objectives.business", "Objectives (one per line)", lines(d.objectives.business), 3, "lines")}
      <div class="grid g3">${inp("objectives.sales_targets.qualified_leads", "Qualified leads target", tg.qualified_leads, "num")}${inp("objectives.sales_targets.meetings", "Meetings target", tg.meetings, "num")}${inp("objectives.sales_targets.period", "Period", tg.period)}</div></div>
      <div class="card"><h2>Outreach channels</h2>${inp("channels.preferred", "Preferred channels (comma)", (d.channels.preferred || []).join(", "), "csv")}
      <div class="row between" style="margin-top:6px"><h3>Channel rules by region</h3><button class="btn sm" data-act="addrow" data-path="channels.regions" data-tpl='{"region":"","email_allowed":true,"linkedin_allowed":true,"notes":""}' ${ro}>+ Add region</button></div>
      <p class="small muted">Outreach drafts automatically drop channels a region does not allow. The first row is the default.</p>
      ${d.channels.regions.map((r, i) => `<div class="grid" style="grid-template-columns:1fr 110px 120px 2fr auto;gap:8px;align-items:end">${inp(`channels.regions.${i}.region`, "Region", r.region)}
        ${chk(`channels.regions.${i}.email_allowed`, "Email allowed", r.email_allowed)}${chk(`channels.regions.${i}.linkedin_allowed`, "LinkedIn allowed", r.linkedin_allowed)}${inp(`channels.regions.${i}.notes`, "Notes / lawful basis", r.notes)}
        <div class="field"><button class="btn sm bad" data-act="delrow" data-path="channels.regions" data-i="${i}" ${ro}>×</button></div></div>`).join("")}</div>`;
  } else if (tab === "signals") {
    const s = d.signals;
    body = `<div class="card"><h2>Signal types to watch</h2><div class="grid g2">${m.signal_types.map((t) => `<label class="row" style="font-weight:500;color:var(--text)"><input type="checkbox" style="width:auto" data-sigtype="${t.key}" ${s.types.includes(t.key) ? "checked" : ""} ${ro}> ${esc(t.label)} <span class="faint small">(default ${t.default_strength})</span></label>`).join("")}</div></div>
      <div class="card"><h2>Where to look</h2>
      ${area("signals.queries", "News search queries (one per line). Leave empty to derive from industries.", lines(s.queries), 6, "lines")}
      ${area("signals.feeds", "RSS / Atom feeds (regulators, trade press, exchanges), one URL per line", lines(s.feeds), 4, "lines")}
      <div class="field"><label>News regions</label><div class="row">${m.news_regions.map((r) => `<label class="row small" style="font-weight:500;margin:0 8px 0 0"><input type="checkbox" style="width:auto" data-region="${r}" ${s.news_regions.includes(r) ? "checked" : ""} ${ro}> ${r}</label>`).join("")}</div></div>
      <div class="grid g3">${inp("signals.lookback_days", "Look-back window (days)", s.lookback_days, "num")}${inp("signals.max_items", "Max items per scan", s.max_items, "num")}
      <div class="field"><label>Automatic scan</label><select data-bind="signals.schedule" ${ro}>${["off", "daily", "weekly"].map((o) => `<option ${(s.schedule || "off") === o ? "selected" : ""}>${o}</option>`).join("")}</select></div></div></div>
      <div class="card"><h2>Research instructions</h2>${area("research_instructions", "What the AI researchers should prioritise and avoid", d.research_instructions, 4)}
      ${area("discovery_questions", "First-call discovery questions (one per line)", lines(d.discovery_questions), 5, "lines")}</div>`;
  }
  return head("Client setup", "Each client configures its own ICP, offer, signals, channels and research rules. Nothing is hard-coded.",
    can("configure") ? `<button class="btn primary" data-act="saveconfig">Save configuration</button>` : `<span class="pill">Read only (${S.me.tenant.role})</span>`) +
    (m.issues.length ? `<div class="banner">${m.issues.map(esc).join(" ")}</div>` : "") +
    `<div class="tabs">${tabs.map(([k, l]) => `<a href="#/setup/${k}" class="${tab === k ? "on" : ""}">${l}</a>`).join("")}</div>` + body;
};
// Plain-language summary of a client's saved configuration (pre-fills the setup assistant).
function describeClient(d) {
  const c = d.company || {}, icp = d.icp || {}, t = (d.objectives || {}).sales_targets || {};
  const list = (a) => (a || []).filter(Boolean).join(", ");
  const parts = [];
  if (c.name) parts.push(`${c.name}${c.value_prop ? ": " + c.value_prop : "."}`);
  if ((c.products || []).length) parts.push("We offer " + c.products.map((p) => p.name + (p.description ? " (" + p.description.toLowerCase() + ")" : "")).join("; ") + ".");
  if ((icp.industries || []).length) parts.push(`We target ${list(icp.industries)}${(icp.regions || []).length ? " in " + list(icp.regions) : ""}.`);
  if (icp.description) parts.push(icp.description);
  const buyers = (d.personas || []).flatMap((p) => p.titles || []).slice(0, 8);
  if (buyers.length) parts.push(`Buyers include ${list(buyers)}.`);
  if (d.research_instructions) parts.push("A good buying signal: " + d.research_instructions);
  const noEmail = ((d.channels || {}).regions || []).filter((r) => r.email_allowed === false).map((r) => r.region);
  if (noEmail.length) parts.push(`Email is not allowed in ${list(noEmail)}; use LinkedIn there.`);
  if (t.qualified_leads) parts.push(`Target: ${t.qualified_leads} qualified leads${t.meetings ? " and " + t.meetings + " meetings" : ""} in ${t.period || "90 days"}.`);
  return parts.join(" ");
}
function inp(path, label, val, t) { return `<div class="field"><label>${esc(label)}</label><input data-bind="${path}" data-t="${t || "text"}" value="${esc(val == null ? "" : val)}" ${can("configure") ? "" : "disabled"}></div>`; }
function area(path, label, val, rows, t) { return `<div class="field"><label>${esc(label)}</label><textarea data-bind="${path}" data-t="${t || "text"}" rows="${rows || 3}" ${can("configure") ? "" : "disabled"}>${esc(val || "")}</textarea></div>`; }
function chk(path, label, val) { return `<div class="field"><label>${esc(label)}</label><input type="checkbox" style="width:auto" data-bind="${path}" data-t="bool" ${val ? "checked" : ""} ${can("configure") ? "" : "disabled"}></div>`; }

function setPath(obj, path, val) {
  const ks = path.split(".");
  let o = obj;
  ks.slice(0, -1).forEach((k) => { if (o[k] == null) o[k] = {}; o = o[k]; });
  o[ks[ks.length - 1]] = val;
}
function getPath(obj, path) { return path.split(".").reduce((o, k) => (o == null ? o : o[k]), obj); }
document.addEventListener("input", (e) => {
  const el = e.target;
  if (!el.dataset || !el.dataset.bind || !S.draft) return;
  const t = el.dataset.t;
  let v = t === "bool" ? el.checked : el.value;
  if (t === "lines") v = el.value.split("\n").map((x) => x.trim()).filter(Boolean);
  if (t === "csv") v = el.value.split(",").map((x) => x.trim()).filter(Boolean);
  if (t === "num") v = el.value === "" ? 0 : Number(el.value);
  setPath(S.draft, el.dataset.bind, v);
  if (el.dataset.bind.startsWith("scoring.weights")) updateWeightSum();
});
document.addEventListener("change", (e) => {
  const el = e.target;
  if (!S.draft) return;
  if (el.dataset && el.dataset.bind && (el.tagName === "SELECT" || el.type === "checkbox")) {
    setPath(S.draft, el.dataset.bind, el.dataset.t === "bool" ? el.checked : el.value);
  }
  if (el.dataset && el.dataset.sigtype) {
    const set = new Set(S.draft.signals.types); el.checked ? set.add(el.dataset.sigtype) : set.delete(el.dataset.sigtype); S.draft.signals.types = [...set];
  }
  if (el.dataset && el.dataset.region) {
    const set = new Set(S.draft.signals.news_regions); el.checked ? set.add(el.dataset.region) : set.delete(el.dataset.region); S.draft.signals.news_regions = [...set];
  }
});

// ---------- Module 2: signals
const STRENGTH_INFO = { Strong: "named amount, date or place", Medium: "specific but no figures", Weak: "vague, or a single job post" };
const CONF_INFO = { "Verified": "checked by a person against the source", "Strongly supported": "major/regulator source + a second source of the same type",
  "Partially verified": "company confirmed, some corroboration", "Unverified": "single source, not yet checked", "Conflicting evidence": "sources disagree or were rejected" };
const TYPE_INFO = { funding: "raises, investments, IPOs", leadership: "new CEO/CIO, appointments", expansion: "new office, plant, market entry", hiring: "hiring drives, headcount",
  technology: "cloud, AI, digital transformation", product: "launches, new products", mna: "acquisitions, mergers, stakes", regulatory: "licences, approvals, new rules",
  initiative: "partnerships, strategic programmes", vendor_change: "RFPs, tenders, switching providers" };
const STATUS_INFO = { active: "everything except dismissed", pinned: "kept at the top", "": "including dismissed", new: "not reviewed yet", reviewed: "looked at by the team",
  promoted: "already turned into an opportunity", dismissed: "marked not relevant" };
PAGES.signals = async () => {
  const sc = await api("/api/scan-config");
  const f = S.filters.signals || (S.filters.signals = { q: "", type: "", strength: "", conf: "", status: "active", scope: "all" });
  const everything = (await records("signal", { limit: 1000 })).filter((s) => inRegion(s.company));
  const run = (sc.runs || [])[0];
  const runIds = new Set(run ? [...(run.signal_ids || []), ...(run.set_aside_ids || [])] : []);
  const byStatus = (list) => f.status === "pinned" ? list.filter((s) => s.pinned && s.status !== "dismissed")
    : f.status === "active" ? list.filter((s) => s.status !== "dismissed") : f.status ? list.filter((s) => s.status === f.status) : list;
  let base = byStatus(everything);
  if (f.scope === "latest") base = base.filter((s) => runIds.has(s.id));
  let items = base.filter((s) => (!f.type || s.type === f.type) && (!f.strength || s.strength === f.strength) && (!f.conf || (s.confidence || {}).class === f.conf));
  if (f.q) items = items.filter((s) => JSON.stringify(s).toLowerCase().includes(f.q.toLowerCase()));
  items.sort((a, b) => (b.pinned - a.pinned) || ((b.published_at || 0) - (a.published_at || 0)));
  // If nothing matches all filters, show the closest signals and say which filters each one meets.
  const nearest = items.length ? [] : base.map((s) => {
    const checks = [[f.strength, s.strength === f.strength, f.strength], [f.type, s.type === f.type, (sc.types.find((x) => x.key === f.type) || {}).label],
      [f.conf, (s.confidence || {}).class === f.conf, f.conf], [f.q, f.q && JSON.stringify(s).toLowerCase().includes(f.q.toLowerCase()), "“" + f.q + "”"]].filter((c) => c[0]);
    return { s, hits: checks.filter((c) => c[1]).map((c) => c[2]), miss: checks.filter((c) => !c[1]).map((c) => c[2]) };
  }).filter((x) => x.hits.length).sort((a, b) => b.hits.length - a.hits.length || (b.s.published_at || 0) - (a.s.published_at || 0)).slice(0, 10);
  // Counts per option come from the signals in view (status/scope), so each number is what that option alone would show.
  const others = (skip) => base.filter((s) => (skip === "type" || !f.type || s.type === f.type) && (skip === "strength" || !f.strength || s.strength === f.strength)
    && (skip === "conf" || !f.conf || (s.confidence || {}).class === f.conf));
  const nIn = (skip) => (test) => others(skip).filter(test).length;
  const n = (test) => base.filter(test).length;
  const opt = (val, cur, label, info, cnt) => `<option value="${esc(val)}" ${cur === val ? "selected" : ""} ${cnt === 0 && cur !== val ? "disabled" : ""}>${esc(label)} (${cnt})${info ? " · " + esc(info) : cnt === 0 ? " · none yet" : ""}</option>`;
  const lbl = (t) => (sc.types.find((x) => x.key === t) || {}).label || t;
  const explain = [f.strength ? `<b>${esc(f.strength)}</b>: ${esc(STRENGTH_INFO[f.strength])}` : "", f.type ? `<b>${esc(lbl(f.type))}</b>: ${esc(TYPE_INFO[f.type] || "")}` : "",
    f.conf ? `<b>${esc(f.conf)}</b>: ${esc(CONF_INFO[f.conf])}` : "", `<b>Status</b>: ${esc(STATUS_INFO[f.status] || f.status)}`].filter(Boolean).join(" · ");
  return head("Buying signals", `Live, dated public signals with source links. ${everything.length} total${f.scope === "latest" ? " · showing the latest scan" : ""}.`,
    can("write") ? `<button class="btn" data-act="addsignal">+ Add from URL</button><button class="btn" data-act="customscan">Scan a custom query</button>` : "") +
    `<div class="card" style="margin-bottom:12px">
      <div class="row" style="flex-wrap:wrap">
        <input id="f_q" placeholder="Search signals, companies, publishers" value="${esc(f.q)}" style="flex:2;min-width:200px">
        <select id="f_strength" style="flex:1;min-width:150px" title="Strength: how specific the event is">${opt("", f.strength, "All strengths", "", nIn("strength")(() => true))}${sc.strengths.map((x) => opt(x, f.strength, x, STRENGTH_INFO[x], nIn("strength")((s) => s.strength === x))).join("")}</select>
        <select id="f_type" style="flex:1;min-width:150px" title="Signal type: what kind of event it is">${opt("", f.type, "All signal types", "", nIn("type")(() => true))}${sc.types.map((t) => opt(t.key, f.type, t.label, TYPE_INFO[t.key], nIn("type")((s) => s.type === t.key))).join("")}</select>
        <select id="f_conf" style="flex:1;min-width:150px" title="Confidence: how well the evidence supports it">${opt("", f.conf, "All confidence", "", nIn("conf")(() => true))}${sc.confidence_classes.map((c) => opt(c, f.conf, c, CONF_INFO[c], nIn("conf")((s) => (s.confidence || {}).class === c))).join("")}</select>
        <select id="f_status" style="flex:1;min-width:130px" title="Status: where it is in the workflow">${[["active", "Not dismissed"], ["pinned", "★ Pinned"], ["", "All"], ["new", "New"], ["reviewed", "Reviewed"], ["promoted", "Has opportunity"], ["dismissed", "Dismissed"]].map(([v, l]) => opt(v, f.status, l, STATUS_INFO[v], (v === "pinned" ? everything.filter((s) => s.pinned && s.status !== "dismissed") : v === "active" ? everything.filter((s) => s.status !== "dismissed") : v ? everything.filter((s) => s.status === v) : everything).length)).join("")}</select>
      </div>
      <div class="small muted" style="margin-top:8px">ⓘ Showing <b>${items.length}</b> of ${base.length}. ${explain}${f.type || f.strength || f.conf || f.q ? ` · <a href="#" data-act="clearsigfilters">Clear filters</a>` : ""}</div></div>` +
    (run ? scanRunPanel(run, f) : "") +
    (items.length ? items.map(signalCard).join("") : nearest.length ? `<div class="banner info">No signal matches every filter you chose. Showing the <b>${nearest.length}</b> closest signals, matching as many of your filters as possible: each card says which ones it meets.</div>` + nearest.map((x) => `<div class="small" style="margin:0 0 4px 4px">Matches: <b>${esc(x.hits.join(", ") || "none of the filters")}</b>${x.miss.length ? ` · not: ${esc(x.miss.join(", "))}` : ""}</div>` + signalCard(x.s)).join("") : emptyCard("No signals match these filters",
      "Filters only narrow the signals already found; they never start a scan. Try another option or clear the filters.",
      `<button class="btn primary" data-act="clearsigfilters">Clear filters</button>${f.scope === "latest" ? ` <button class="btn" data-act="scanscope" data-v="all">Show all results</button>` : ""}`));
};
function scanRunPanel(run, f) {
  const done = run.status === "done";
  return `<div class="card" style="margin-bottom:12px"><div class="row between"><div><h2 style="margin:0">Latest scan ${done ? P("ok", "complete") : P("warn", run.status)}</h2>
      <div class="small muted">${new Date((run.started_at || 0) * 1000).toLocaleString()} · by ${esc(run.by || "")} · ${run.mode ? ` · ${run.mode === "ai" ? "AI classification" : "rule-based classification (no AI key or credit)"}` : ""}</div></div>
      <div class="row"><button class="btn sm ${f.scope === "latest" ? "primary" : ""}" data-act="scanscope" data-v="${f.scope === "latest" ? "all" : "latest"}">${f.scope === "latest" ? "Showing this scan's results · show all" : "Show only this scan's results"}</button></div></div>
    <div class="flow" style="margin-top:10px;flex-wrap:wrap">${(run.steps || []).map((x, i) => `<div class="step" title="${esc(x.detail)}"><div class="l">${i + 1}. ${esc(x.step)}</div><div style="font-weight:700;font-size:18px">${x.count}</div><div class="small faint" style="max-width:220px">${esc(x.detail)}</div></div>`).join('<div class="faint" style="align-self:center">›</div>')}</div>
    ${(run.errors || []).length ? `<details class="small"><summary>${run.errors.length} source error(s)</summary>${run.errors.map((e) => `<div class="faint">${esc(String(e))}</div>`).join("")}</details>` : ""}</div>`;
}
AFTER.signals = () => {
  const f = S.filters.signals;
  const bind = (id, k) => { const el = document.getElementById(id); el.onchange = () => { f[k] = el.value; f.scope = "all"; render(); }; };
  bind("f_type", "type"); bind("f_conf", "conf"); bind("f_status", "status"); bind("f_strength", "strength");
  const q = document.getElementById("f_q");
  q.onkeydown = (e) => { if (e.key === "Enter") { f.q = q.value; render(); } };
};
function signalCard(s) {
  const c = s.confidence || {}, inf = s.inference || {}, facts = s.facts || {};
  return `<div class="card signal">
    <div class="row between"><div class="t">${ext(s.source_url, s.title)}</div>
      <div class="row">${s.pinned ? P("acc", "★ Pinned") : ""}${confPill(c.class)}</div></div>
    <div class="row small muted" style="margin:4px 0 8px">${esc(s.publisher || s.publisher_domain)} · published ${fmtDate(s.published_at)} · detected ${ago(s.detected_at)} · ${P("line", s.type_label)} ${s.country ? P("line", "🌐 " + s.country) : ""} ${strengthPill(s.strength)} ${s.status === "dismissed" ? P("", "dismissed") : ""}</div>
    <div class="row small" style="margin-bottom:8px">Company: <b>${s.account_id ? `<a href="#/account/${s.account_id}">${esc(s.company)}</a>` : esc(s.company)}</b>
      ${s.company_in_source ? P("ok", "confirmed in source") : P("warn", "pending check")}</div>
    <div class="grid g2">
      <div class="facts small"><div class="tag-fact">Fact · from the source</div>“${esc(facts.evidence_quote || s.title)}”${facts.summary && facts.summary !== s.title ? `<div class="muted" style="margin-top:4px">${esc(facts.summary.slice(0, 280))}</div>` : ""}</div>
      <div class="infer small"><div class="tag-inf">Inference · ${esc(inf.by || "")}</div><b>Why it is relevant</b> (${inf.relevance || 0}/100): ${esc(inf.relevance_note || "")}
        <div style="margin-top:4px"><b>Opportunity for Kotak:</b> ${esc(inf.recommended_action || "")}</div>
        <div style="margin-top:4px" class="faint">Suggested classification: ${/sovereign|pension|authority|government|temasek|\bgic\b|norges|adia|investment corporation/i.test(s.account_name || s.title || "") ? "market intelligence (not a direct target)" : "target opportunity for RM action"} · reviewer to confirm</div></div>
    </div>
    ${(s.pipeline || []).length ? `<details style="margin-top:8px"><summary>How this signal was processed (${s.pipeline.length} steps)</summary><ol class="small muted" style="margin:6px 0;padding-left:18px">${s.pipeline.map((p) => `<li><b style="color:var(--text)">${esc(p.step)}</b>: ${esc(p.detail)}</li>`).join("")}</ol></details>` : ""}
    ${s.status === "filtered" ? `<div class="small" style="color:var(--warn);margin-top:6px">Set aside: ${esc(s.filtered_reason || "outside the scan configuration")}</div>` : ""}
    ${c.reasons ? `<details style="margin-top:8px"><summary>Why “${esc(c.class)}” (evidence score ${c.score})</summary><ul class="small muted">${c.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul></details>` : ""}
  </div>`;
}

// ---------- Module 3: opportunities
PAGES.opportunities = async () => {
  let items = await records("opportunity", { limit: 500 });
  const f = S.filters.opp || (S.filters.opp = { status: "" });
  if (f.status) items = items.filter((o) => o.status === f.status);
  const order = { "Strong opportunity": 0, Possible: 1, Watch: 2, "Not relevant": 3 };
  items.sort((a, b) => order[a.status] - order[b.status] || b.created_at - a.created_at);
  return head("Opportunities", "Signals turned into opportunity briefs: a status and a written rationale, never a number.",
    `<select id="f_os" style="width:auto"><option value="">All statuses</option>${Object.keys(order).map((s) => `<option ${f.status === s ? "selected" : ""}>${s}</option>`).join("")}</select>`) +
    (items.length ? items.map((o) => `<div class="card">
      <div class="row between"><h2 style="margin:0">${o.account_id ? `<a href="#/account/${o.account_id}">${esc(o.company)}</a>` : esc(o.company)}</h2>
        <div class="row">${oppPill(o.status)}${can("write") ? `<select data-act-change="oppstatus" data-id="${o.id}" style="width:auto">${Object.keys(order).map((s) => `<option ${o.status === s ? "selected" : ""}>${s}</option>`).join("")}</select>` : ""}</div></div>
      <div class="facts small" style="margin:10px 0"><div class="tag-fact">What happened (source)</div>${esc(o.what_happened)}
        <div style="margin-top:4px">${(o.evidence || []).map((e) => ext(e.url, (e.publisher || "source") + ", " + fmtDate(e.date))).join(" · ")}</div></div>
      <div class="infer small"><div class="tag-inf">Analysis (inference · ${esc(o.generated_by)})</div>
        <div class="grid g2" style="margin-top:4px">
          <div><b>Why it matters:</b> ${esc(o.why_it_matters)}</div><div><b>Likely business problem:</b> ${esc(o.business_problem)}</div>
          <div><b>Relevant offer:</b> ${esc(o.relevant_offer)}</div><div><b>Why a potential buyer:</b> ${esc(o.why_buyer)}</div>
          <div><b>Likely impact:</b> ${esc(o.business_impact)}</div><div><b>Recommended approach:</b> ${esc(o.recommended_approach)}</div></div>
        <div style="margin-top:6px"><b>Rationale:</b> ${esc(o.rationale)}</div>
        ${(o.open_questions || []).length ? `<div style="margin-top:6px"><b>Still to confirm:</b> ${o.open_questions.map(esc).join(" · ")}</div>` : ""}</div>
      ${can("write") ? `<div class="row" style="margin-top:10px"><a class="btn sm" href="#/account/${o.account_id}">Open account</a></div>` : ""}
    </div>`).join("") : emptyCard("No opportunities yet", "Opportunities are built automatically from relevant signals, or from a signal's “→ Opportunity” button."));
};
AFTER.opportunities = () => { const el = document.getElementById("f_os"); el.onchange = () => { S.filters.opp.status = el.value; render(); }; };

// ---------- Module 4: confidence
PAGES.confidence = async () => {
  const [accounts, sigs] = await Promise.all([records("account", { limit: 1000 }), records("signal", { limit: 1000 })]);
  const counts = {};
  sigs.forEach((s) => { const k = (s.confidence || {}).class || "Not scored"; counts[k] = (counts[k] || 0) + 1; });
  const rows = accounts.filter((a) => a.search_confidence).sort((a, b) => ({ High: 0, Medium: 1, Low: 2 }[a.search_confidence.band] - { High: 0, Medium: 1, Low: 2 }[b.search_confidence.band]));
  return head("Search confidence & evidence validation", "How much the evidence can be trusted. AI inference is never treated as confirmed fact.") +
    `<div class="grid g5" style="margin-bottom:12px">${["Verified", "Strongly supported", "Partially verified", "Unverified", "Conflicting evidence"].map((c) => `<div class="card kpi"><div class="l">${c === "Unverified" ? "Pending check" : c}</div><div class="v">${counts[c] || 0}</div></div>`).join("")}</div>
    <div class="card" style="margin-bottom:12px"><h2>How evidence is scored</h2><div class="grid g3 small muted">
      <div><b>Source authority</b>: regulator and exchange > major publisher > other.</div><div><b>Freshness</b>: days since publication.</div>
      <div><b>Cross-source confirmation</b>: independent publishers on the same account and signal type.</div><div><b>Evidence relevance</b>: fit to the client's offer (inference).</div>
      <div><b>Data completeness</b>: company confirmed, date, link, verbatim quote.</div><div><b>Extraction reliability</b>: person > AI > rules.</div></div>
      <p class="small" style="margin-top:8px">Bands per account: <b>High</b> = 2+ signal categories, recent, specific. Escalate only after human validation. <b>Medium</b> = nurture, no sales escalation. <b>Low</b> = monitor only, no outreach.</p></div>
    <div class="card tablewrap"><h2>Accounts by confidence band</h2>${rows.length ? `<table><tr><th>Account</th><th>Band</th><th class="num">Categories</th><th class="num">Recent</th><th>Specific</th><th>Latest signal</th><th>Next step</th><th>Human validated</th></tr>
      ${rows.map((a) => { const b = a.search_confidence; return `<tr><td><a href="#/account/${a.id}"><b>${esc(a.name)}</b></a></td><td>${bandPill(b.band)}</td><td class="num">${b.categories}</td><td class="num">${b.recent_signals}</td><td>${b.specific ? "Yes" : "No"}</td><td>${fmtDate(b.latest_signal_at)}</td><td class="small">${esc(b.next_step)}</td>
        <td>${b.human_validated ? P("ok", "Validated by " + (b.validated_by || "")) : can("approve") ? `<button class="btn sm" data-act="validateconf" data-id="${a.id}">Validate</button>` : P("", "No")}</td></tr>`; }).join("")}</table>` : '<p class="muted">No accounts yet.</p>'}</div>`;
};

// ---------- Module 5: accounts
PAGES.accounts = async () => {
  const [accounts, sigs, lists, contacts] = await Promise.all([records("account", { limit: 1000 }), records("signal", { limit: 2000 }), records("list"), records("contact", { limit: 2000 })]);
  const f = S.filters.acc || (S.filters.acc = { list: "", q: "", hide: true, min80: false });
  const sc = {}, cc = {};
  sigs.forEach((s) => { if (s.account_id) sc[s.account_id] = (sc[s.account_id] || 0) + 1; });
  contacts.forEach((c) => { cc[c.account_id] = (cc[c.account_id] || 0) + 1; });
  let rows = accounts.filter((a) => inRegion(a.name));
  if (f.list) rows = rows.filter((a) => (a.lists || []).includes(f.list));
  if (f.q) rows = rows.filter((a) => a.name.toLowerCase().includes(f.q.toLowerCase()));
  if (f.hide) rows = rows.filter((a) => !a.excluded);
  if (f.min80) rows = rows.filter((a) => ((a.score || {}).total || 0) >= 80);
  rows.sort((a, b) => ((b.score || {}).total || 0) - ((a.score || {}).total || 0));
  return head("Accounts", "Organisations behind the opportunities. Discovered from signals or added by you, grouped into lists and research projects.",
    `${can("write") ? `<button class="btn" data-act="newlist">+ New list</button><button class="btn primary" data-act="addaccount">+ Add account</button>` : ""}<a class="btn" href="/api/export/account.csv">Export CSV</a>`) +
    `<div class="card" style="margin-bottom:12px"><div class="row"><input id="fa_q" placeholder="Search accounts" value="${esc(f.q)}" style="flex:2;min-width:180px">
      <select id="fa_l" style="flex:1;min-width:160px"><option value="">All accounts</option>${lists.map((l) => `<option value="${l.id}" ${f.list === l.id ? "selected" : ""}>${esc(l.name)}</option>`).join("")}</select>
      <label class="row small" style="margin:0;font-weight:500"><input type="checkbox" id="fa_h" style="width:auto" ${f.hide ? "checked" : ""}> Hide excluded</label>
      <label class="row small" style="margin:0;font-weight:500"><input type="checkbox" id="fa_80" style="width:auto" ${f.min80 ? "checked" : ""}> Score 80+ only</label></div></div>
    <div class="card tablewrap">${rows.length ? `<table><tr><th>Account</th><th>Tier</th><th class="num">Score</th><th>Confidence</th><th class="num">Signals</th><th class="num">People</th><th>Website</th><th>Origin</th></tr>
      ${rows.map((a) => `<tr class="click" data-go="#/account/${a.id}"><td><b>${esc(a.name)}</b>${a.excluded ? " " + P("bad", "excluded") : ""}<div class="small faint">${esc((a.facts || {}).industry || "")}</div></td>
        <td>${tierPill((a.score || {}).tier)}</td><td class="num">${(a.score || {}).total ?? "—"}</td><td>${bandPill((a.search_confidence || {}).band)}</td>
        <td class="num">${sc[a.id] || 0}</td><td class="num">${cc[a.id] || 0}</td><td class="small">${a.website ? (a.website_verified ? "✅ " : "") + esc(a.website.replace(/^https?:\/\//, "")) : '<span class="faint">add website</span>'}</td><td class="small muted">${esc(a.origin)}</td></tr>`).join("")}</table>`
      : emptyCard("No accounts", "Run a scan, or add an account by hand.")}</div>`;
};
AFTER.accounts = () => {
  const f = S.filters.acc;
  document.getElementById("fa_l").onchange = (e) => { f.list = e.target.value; render(); };
  document.getElementById("fa_h").onchange = (e) => { f.hide = e.target.checked; render(); };
  document.getElementById("fa_80").onchange = (e) => { f.min80 = e.target.checked; render(); };
  document.getElementById("fa_q").onkeydown = (e) => { if (e.key === "Enter") { f.q = e.target.value; render(); } };
};

PAGES.account = async () => {
  const d = await api(`/api/accounts/${S.arg}/full`);
  S.cache.account = d;
  const a = d.account, sc = a.score || {}, facts = a.facts || {}, src = a.field_sources || {}, conf = a.search_confidence || {};
  const factRows = Object.entries(facts).filter(([k, v]) => v && (!Array.isArray(v) || v.length));
  return `<div class="small" style="margin-bottom:6px"><a href="#/accounts">← Accounts</a></div>` +
    head(esc(a.name), `${a.website ? ext(a.website.startsWith("http") ? a.website : "https://" + a.website, a.website) : '<span class="faint">No website yet</span>'} · ${esc(a.verification || "")} · origin: ${esc(a.origin)}${a.country ? " · " + esc(a.country) : ""} · RM: ${a.rm_user_id ? "assigned" : "<a href='#' data-act='editaccount'>assign an RM</a>"}`,
      can("write") ? `<button class="btn" data-act="editaccount">Edit</button><button class="btn" data-act="enrich" data-id="${a.id}">Research website</button><button class="btn" data-act="rescore" data-id="${a.id}">Rescore</button>` : "") +
    `<div class="grid g4" style="margin-bottom:12px">
      <div class="card kpi"><div class="l">GTM priority score</div><div class="v">${sc.total ?? "—"}</div><div>${tierPill(sc.tier)}</div></div>
      <div class="card kpi"><div class="l">Response SLA</div><div style="font-weight:600;margin-top:6px">${esc(sc.sla || "—")}</div>${sc.gate ? `<div class="small" style="color:var(--warn)">${esc(sc.gate)}</div>` : ""}</div>
      <div class="card kpi"><div class="l">Search confidence</div><div style="margin-top:6px">${bandPill(conf.band)}</div><div class="small muted">${esc(conf.next_step || "")}</div></div>
      <div class="card kpi"><div class="l">Pipeline</div><div class="small" style="margin-top:6px">${d.signals.length} signals · ${d.opportunities.length} opportunities · ${d.contacts.length} people · ${d.leads.length} leads · ${d.handovers.length} handovers</div></div></div>
    <div class="grid g2">
      <div class="card"><h2>Why this score</h2><table class="breakdown"><tr><th>Factor</th><th class="num">Weight</th><th class="num">Factor</th><th class="num">Points</th></tr>
        ${(sc.breakdown || []).map((b) => `<tr><td><b>${esc(b.label)}</b><div class="small muted">${esc(b.reason)}</div></td><td class="num">${b.weight}</td><td class="num">${b.factor}</td><td class="num">${b.points}</td></tr>`).join("")}</table></div>
      <div class="card"><h2>Company intelligence</h2>${factRows.length ? `<table>${factRows.map(([k, v]) => `<tr><td class="small muted" style="width:34%">${esc(k.replace(/_/g, " "))}</td><td class="small">${esc(Array.isArray(v) ? v.join(", ") : v)}${src[k] ? `<div>${src[k].startsWith("http") ? ext(src[k], "source") : `<span class="faint">${esc(src[k])}</span>`}</div>` : ""}</td></tr>`).join("")}</table>` : `<p class="muted">Add the official website, then click “Research website”. Facts are read from the company's own pages with a link to each.</p>`}
        ${(a.inference || {}).challenges ? `<div class="infer small" style="margin-top:8px"><div class="tag-inf">Likely challenges (inference)</div>${a.inference.challenges.map(esc).join(" · ")}</div>` : ""}</div>
      <div class="card"><h2>Account ecosystem</h2><table>${(a.ecosystem || []).map((e, i) => `<tr><td class="small muted" style="width:34%">${esc(e.role)}</td><td class="small">${esc(e.value)} ${e.verified ? P("ok", "verified") : P("warn", "unverified")} ${e.source_url ? ext(e.source_url, "source") : ""}</td></tr>`).join("")}</table>
        ${can("write") ? `<button class="btn sm" data-act="editeco" style="margin-top:8px">Edit ecosystem</button>` : ""}</div>
      <div class="card"><div class="row between"><h2>Buying committee</h2>${can("write") ? `<button class="btn sm" data-act="addcontact" data-id="${a.id}">+ Add person</button>` : ""}</div>
        <table>${d.committee.map((c) => `<tr><td class="small"><b>${esc(c.label)}</b><div class="faint">${esc((c.titles || []).join(", "))}</div></td><td>${P(c.verified ? "ok" : c.named ? "warn" : "line", c.status)}</td></tr>`).join("")}</table></div>
    </div>
    <div class="card" style="margin-top:12px"><h2>Decision makers</h2>${contactsTable(d.contacts, false)}</div>
    <div class="card"><h2>Signals</h2>${d.signals.length ? d.signals.map((s) => `<div style="padding:6px 0;border-bottom:1px solid var(--line)" class="small"><div class="row between">${ext(s.source_url, s.title)}${confPill((s.confidence || {}).class)}</div><span class="faint">${esc(s.publisher)} · ${fmtDate(s.published_at)} · ${esc(s.type_label)} · ${esc(s.strength)}</span></div>`).join("") : '<p class="muted">No signals linked.</p>'}</div>
    <div class="card"><h2>Opportunities</h2>${d.opportunities.length ? d.opportunities.map((o) => `<div class="small" style="padding:6px 0;border-bottom:1px solid var(--line)">${oppPill(o.status)} <b>${esc(o.relevant_offer)}</b>: ${esc(o.why_it_matters)} <span class="faint">${esc(o.rationale)}</span></div>`).join("") : '<p class="muted">None yet.</p>'}</div>
    <div class="grid g2"><div class="card"><h2>Outreach</h2>${d.sequences.length ? d.sequences.map((q) => `<div class="small" style="padding:4px 0">${esc(q.contact_name)} · ${P("line", q.status.replace("_", " "))} · ${q.steps.filter((s) => s.status === "sent").length}/${q.steps.length} sent <a href="#/outreach">open</a></div>`).join("") : '<p class="muted">No sequences.</p>'}</div>
      <div class="card"><h2>Leads and handover</h2>${d.leads.length ? d.leads.map((l) => `<div class="small" style="padding:4px 0">${esc(l.contact_name)} ${stagePill(l.status)} <a href="#/leads">open</a></div>`).join("") : '<p class="muted">No leads.</p>'}
        ${d.handovers.map((h) => `<div class="small">Handover: ${P(h.status === "accepted" ? "ok" : h.status === "rejected" ? "bad" : "warn", h.status.replace("_", " "))} <a href="#/handover">open</a></div>`).join("")}</div></div>`;
};

function contactsTable(contacts, showAccount) {
  if (!contacts.length) return `<p class="muted">No people yet. “Research website” reads the company's leadership pages; you can also add people with a source link.</p>`;
  return `<div class="tablewrap"><table><tr><th>Name</th>${showAccount ? "<th>Account</th>" : ""}<th>Role in decision</th><th>Source</th><th>Status</th><th></th></tr>
    ${contacts.map((c) => `<tr><td><b>${esc(c.name)}</b><div class="small muted">${esc(c.title)}</div>${c.email ? `<div class="small">${esc(c.email)}</div>` : ""}${c.profile_url ? `<div class="small">${ext(c.profile_url, "profile")}</div>` : ""}</td>
      ${showAccount ? `<td><a href="#/account/${c.account_id}">${esc(c.account_name || "account")}</a></td>` : ""}
      <td class="small">${roleLabel(c.role)}</td><td class="small">${ext(c.source_url, (c.source_type || "").replace("_", " ") || "source")}</td>
      <td>${c.verified ? P("ok", "Verified") : P("warn", "Pending check")}<div class="small faint">${esc(c.verification_note || "")}</div></td>
      <td><div class="row">${can("write") ? `<button class="btn sm" data-act="editprofile" data-id="${c.id}" data-url="${esc(c.profile_url || "")}">LinkedIn link</button>
        <button class="btn sm" data-act="verifycontact" data-id="${c.id}" data-v="${c.verified ? 0 : 1}">${c.verified ? "Unverify" : "Verify"}</button>
        <button class="btn sm primary" data-act="draftoutreach" data-id="${c.id}" ${c.verified ? "" : 'title="Verify first"'}>Draft outreach</button>` : ""}</div></td></tr>`).join("")}</table></div>`;
}

// ---------- Module 6: decision makers
// New fund formations: only funds with a verified registration or approval, managed by a US or Europe company.
// Add an entry here after checking the source page yourself.
const FUND_FORMATIONS = [
  { fund: "TPT Property Fund (reserved investor fund, £215m)", manager: "TPT Investment Management (UK)", date: "26 Nov 2026 · launched", publisher: "Property Week", source: "https://www.propertyweek.com/news/tpt-investment-management-launches-new-215m-property-fund" },
  { fund: "M&G Catalyst Growth Equity Fund", manager: "M&G Investments (UK)", date: "24 Nov 2026 · first close, $900m", publisher: "Professional Pensions", source: "https://www.professionalpensions.com/news/4539425/gs-catalyst-raises-usd900m-scale-innovative-private-companies" },
  { fund: "Roundhill S&P 500 Defensive Income ETF (DINK)", manager: "Roundhill Investments (US)", date: "1 Dec 2026 · launched", publisher: "FF News", source: "https://ffnews.com/news/roundhill-investments-launches-s-p-500-defensive-income-etf-dink-534c4898" },
  { fund: "WisdomTree Global Defined Return Autocallable Active UCITS ETF (GDRT)", manager: "WisdomTree (US-listed, UK and Europe operations)", date: "1 Dec 2026 · trading on Xetra, Borsa Italiana and SIX; LSE listing 2 Dec", publisher: "ETF Express", source: "https://etfexpress.com/2026/12/01/wisdomtree-expands-autocallable-etf-range/" },
  { fund: "Zacks All-Cap Core ETF (ALLZ)", manager: "Zacks Investment Management (US)", date: "21 Nov 2026 · launched", publisher: "ETF Express", source: "https://etfexpress.com/2026/11/26/us-etf-launches-from-19th-to-26th-november-2026/" },
  { fund: "Zacks Small-Cap Core ETF (ZCAP)", manager: "Zacks Investment Management (US)", date: "21 Nov 2026 · launched", publisher: "ETF Express", source: "https://etfexpress.com/2026/11/26/us-etf-launches-from-19th-to-26th-november-2026/" },
  { fund: "AB Equity Income ETF (DIVA)", manager: "AllianceBernstein (US)", date: "24 Nov 2026 · launched", publisher: "ETF Express", source: "https://etfexpress.com/2026/11/26/us-etf-launches-from-19th-to-26th-november-2026/" },
  { fund: "Harbor Arena Structured Income ETF (YLDS)", manager: "Harbor Capital Advisors (US)", date: "20 Nov 2026 · launched", publisher: "ETF Express", source: "https://etfexpress.com/2026/11/26/us-etf-launches-from-19th-to-26th-november-2026/" },
];
PAGES.formation = async () => head("New fund formations", "Funds newly registered or approved, managed by US and Europe companies. Each entry needs a source link checked by a person.", "") +
  (FUND_FORMATIONS.length
    ? `<div class="card tablewrap"><table><tr><th>Fund</th><th>Manager</th><th>Registered or approved</th><th>Source</th></tr>${FUND_FORMATIONS.map((f) => `<tr><td><b>${esc(f.fund)}</b></td><td>${esc(f.manager)}</td><td>${esc(f.date)}</td><td><a href="${esc(f.source)}" target="_blank" rel="noopener">${esc(f.publisher)}</a></td></tr>`).join("")}</table></div>`
    : emptyCard("No verified formations yet", "No new fund registration or approval has been verified for a US or Europe company. Entries appear here once their source has been checked."));

PAGES.people = async () => {
  const [contacts, accounts] = await Promise.all([records("contact", { limit: 2000 }), records("account", { limit: 2000 })]);
  const names = Object.fromEntries(accounts.map((a) => [a.id, a.name]));
  contacts.forEach((c) => (c.account_name = names[c.account_id]));
  const f = S.filters.people || (S.filters.people = { v: "" });
  let rows = contacts;
  if (f.v) rows = rows.filter((c) => (f.v === "y") === !!c.verified);
  return head("Decision makers", "Buying-committee members mapped to accounts. Every person has a source link; nobody is invented, and unverified people are never shown as verified.",
    `<select id="fp_v" style="width:auto"><option value="">All</option><option value="y" ${f.v === "y" ? "selected" : ""}>Verified</option><option value="n" ${f.v === "n" ? "selected" : ""}>Pending check</option></select><a class="btn" href="/api/export/contact.csv">Export CSV</a>`) +
    `<div class="banner info">Allowed sources: company leadership pages, public professional profiles checked by a person, conference and press releases, and licensed databases within their terms. Personal social media accounts are never scraped.</div>
    <div class="card">${contactsTable(rows, true)}</div>`;
};
AFTER.people = () => { document.getElementById("fp_v").onchange = (e) => { S.filters.people.v = e.target.value; render(); }; };

// ---------- Module 7: scoring
PAGES.scoring = async () => {
  await loadConfig();
  const accounts = (await records("account", { limit: 2000 })).filter((a) => a.score && !a.excluded).sort((a, b) => b.score.total - a.score.total);
  const w = S.draft.scoring.weights, t = S.draft.scoring.tiers, sla = S.draft.scoring.sla, labels = S.meta.weight_labels;
  return head("Dynamic GTM scoring", "Configurable weights per client. Every score explains itself.", can("configure") ? `<button class="btn primary" data-act="savescoring">Save and rescore all</button>` : "") +
    `<div class="grid g2"><div class="card"><h2>Weights <span id="wsum" class="pill"></span></h2>
      ${Object.keys(w).map((k) => `<div class="row" style="margin:6px 0"><span style="flex:1">${esc(labels[k])}</span><input type="number" min="0" max="100" style="width:80px" data-bind="scoring.weights.${k}" data-t="num" value="${w[k]}" ${can("configure") ? "" : "disabled"}></div>`).join("")}</div>
      <div class="card"><h2>Tiers and response SLA</h2>
      ${[["hot", "Hot"], ["high", "High"], ["medium", "Medium"]].map(([k, l]) => `<div class="grid" style="grid-template-columns:90px 90px 1fr;gap:8px;align-items:end">${`<div class="field"><label>${l}</label>${tierPill(l)}</div>`}${inp("scoring.tiers." + k, "From score", t[k], "num")}${inp("scoring.sla." + k, "Action / SLA", sla[k])}</div>`).join("")}
      ${inp("scoring.sla.nurture", "Nurture (below Medium): action", sla.nurture)}
      <p class="small muted">Hot also needs a High search-confidence band, so a high number alone never triggers a 24-hour sales call.</p></div></div>
    <div class="card tablewrap" style="margin-top:12px"><h2>Ranked accounts</h2>${accounts.length ? `<table><tr><th>#</th><th>Account</th><th>Tier</th><th class="num">Score</th>${Object.keys(w).map((k) => `<th class="num" title="${esc(labels[k])}">${esc(labels[k].split(" ")[0])}</th>`).join("")}</tr>
      ${accounts.slice(0, 200).map((a, i) => `<tr class="click" data-go="#/account/${a.id}"><td class="faint">${i + 1}</td><td><b>${esc(a.name)}</b></td><td>${tierPill(a.score.tier)}</td><td class="num"><b>${a.score.total}</b></td>${a.score.breakdown.map((b) => `<td class="num small" title="${esc(b.reason)}">${b.points}</td>`).join("")}</tr>`).join("")}</table>` : '<p class="muted">No scored accounts yet.</p>'}</div>`;
};
AFTER.scoring = () => updateWeightSum();
function updateWeightSum() {
  const el = document.getElementById("wsum");
  if (!el || !S.draft) return;
  const sum = Object.values(S.draft.scoring.weights).reduce((a, b) => a + Number(b || 0), 0);
  el.textContent = "Total " + sum + (sum === 100 ? " ✓" : " (must be 100)");
  el.className = "pill " + (sum === 100 ? "ok" : "bad");
}

// ---------- Module 8: outreach
PAGES.outreach = async () => {
  const seqs = await records("sequence", { limit: 500 });
  const order = { pending_approval: 0, approved: 1, active: 2, completed: 3 };
  seqs.sort((a, b) => ((b.outreach_mode === "evolvworks") - (a.outreach_mode === "evolvworks")) || (order[a.status] ?? 9) - (order[b.status] ?? 9) || b.created_at - a.created_at);
  const requested = seqs.filter((q) => q.outreach_mode === "evolvworks").length;
  return head("AI outreach engine", "Personalised sequences built from verified signals. A person approves every message before it is sent.") +
    (requested ? `<div class="banner info"><b>${requested}</b> RM request${requested === 1 ? "" : "s"} for EvolvWorks outreach: shown first below. Approve the messages, send, and log replies; the tracker updates automatically.</div>` : "") +
    `<div class="banner info">Workflow: draft (AI) → edit → <b>approve</b> (admin or owner) → send from your email or LinkedIn tool → mark sent → log replies. Unapproved messages cannot be marked as sent.</div>` +
    (seqs.length ? seqs.map((q) => `<div class="card"><div class="row between"><div><h2 style="margin:0">${esc(q.contact_name)} · <a href="#/account/${q.account_id}">${esc(q.account_name)}</a></h2>
        <div class="small muted">Built on ${ext(q.signal_url, "this signal")} · ${esc(q.kind)} · drafted by ${esc(q.generated_by)} ${q.angle ? "· angle: " + esc(q.angle) : ""}</div>
        <div class="small muted">Channel rule: ${esc(q.channel_rule.region || "Default")}: email ${q.channel_rule.email_allowed ? "allowed" : "<b>not allowed</b>"}, LinkedIn ${q.channel_rule.linkedin_allowed ? "allowed" : "not allowed"}</div></div>
        <div class="row">${q.outreach_mode ? P(q.outreach_mode === "evolvworks" ? "acc" : "info", q.outreach_mode === "evolvworks" ? "RM requested EvolvWorks outreach" : "RM doing outreach") : ""}${q.execution_status ? `<span class="small faint">${esc(q.execution_status)}${q.requested_by ? " · " + esc(q.requested_by) + " " + ago(q.requested_at) : ""}</span>` : ""}
        ${P(q.status === "pending_approval" ? "warn" : q.status === "approved" ? "ok" : "acc", q.status.replace("_", " "))}</div></div>
      ${q.steps.map((s) => `<div class="sep"></div><div class="row between"><div class="row"><b>Step ${s.n}</b> ${P("line", "Day " + s.day)} ${P("info", s.channel)} ${P(s.status === "sent" ? "ok" : s.status === "approved" ? "acc" : "warn", s.status)}
          ${s.checks && !s.checks.references_account_or_signal ? P("bad", "does not mention the account or signal") : ""}</div><span class="small faint">${esc(s.purpose)}</span></div>
        ${s.status === "sent" ? `<div class="msg" style="margin-top:6px">${s.subject ? "<b>" + esc(s.subject) + "</b>\n\n" : ""}${esc(s.body)}</div>` :
          `${s.channel === "email" ? `<input style="margin-top:6px" id="sub_${q.id}_${s.n}" value="${esc(s.subject)}" placeholder="Subject">` : ""}<textarea id="body_${q.id}_${s.n}" rows="${Math.min(10, 3 + Math.ceil(s.body.length / 110))}" style="margin-top:6px">${esc(s.body)}</textarea>`}
        <div class="row small" style="margin-top:6px">${s.approved_by ? `<span class="faint">Approved by ${esc(s.approved_by)} ${ago(s.approved_at)}</span>` : ""}${s.sent_at ? `<span class="faint">· sent ${ago(s.sent_at)}</span>` : ""}
          ${s.reply ? `<span>${P("ok", "Reply")} ${esc(s.reply.summary)}</span>` : ""}
          <span class="grow"></span>
          ${s.status !== "sent" && can("write") ? `<button class="btn sm" data-act="editstep" data-id="${q.id}" data-n="${s.n}">Save edit</button>` : ""}
          ${s.status === "draft" && can("approve") ? `<button class="btn sm ok" data-act="approvestep" data-id="${q.id}" data-n="${s.n}">Approve</button>` : ""}
          ${s.status === "approved" && can("write") ? `<button class="btn sm primary" data-act="sentstep" data-id="${q.id}" data-n="${s.n}">Mark sent</button>` : ""}
          ${s.status === "sent" && !s.reply ? `<button class="btn sm" data-act="replystep" data-id="${q.id}" data-n="${s.n}">Log reply</button>` : ""}
          <button class="btn sm" data-act="copy" data-id="${q.id}" data-n="${s.n}">Copy</button></div>`).join("")}
    </div>`).join("") : emptyCard("No outreach yet", "Open an account, verify a decision maker, then click “Draft outreach”."));
};

// ---------- Module 9: content
PAGES.content = async () => {
  const [items, types, accounts] = await Promise.all([records("content", { limit: 300 }), api("/api/content/types"), records("account", { limit: 500 })]);
  return head("GTM content intelligence", "Content generated from the client's positioning and real research. No invented case studies or numbers.",
    can("write") ? `<button class="btn primary" data-act="gencontent">+ Generate content</button>` : "") +
    (items.length ? items.map((c) => `<div class="card"><div class="row between"><div><h2 style="margin:0">${esc(c.title)}</h2><div class="small muted">${esc(c.type_label)} ${c.persona ? "· " + esc(c.persona) : ""} ${c.industry ? "· " + esc(c.industry) : ""} · ${esc(c.generated_by)} · ${ago(c.created_at)}</div></div>
        <div class="row">${P(c.status === "approved" ? "ok" : c.status === "archived" ? "" : "warn", c.status)}${c.status !== "approved" && can("approve") ? `<button class="btn sm ok" data-act="approvecontent" data-id="${c.id}">Approve</button>` : ""}<button class="btn sm" data-act="archivecontent" data-id="${c.id}">Archive</button></div></div>
      <div class="msg" style="margin-top:10px">${esc(c.body)}</div>
      ${(c.sources || []).length ? `<div class="small" style="margin-top:8px"><b>Sources:</b> ${c.sources.map((u) => ext(u, (u.split("/")[2] || u))).join(" · ")}</div>` : ""}</div>`).join("")
      : emptyCard("No content yet", "Generate LinkedIn posts, emails, landing pages, sales briefs and campaign concepts from your research."));
};
S.contentTypes = null;

// ---------- Module 10: leads
PAGES.leads = async () => {
  const [leads, briefs] = await Promise.all([records("lead", { limit: 2000 }), records("brief", { limit: 500 })]);
  const stages = ["New", "Engaged", "Qualified", "Sales-ready", "Nurture", "Disqualified"];
  // RM reactions to released intelligence: Accept / Hold / Reject, instructions, and emails sent.
  const RESP = { actioned: ["ok", "Accepted"], parked: ["warn", "On hold"], rejected: ["bad", "Rejected"] };
  const reacted = briefs.filter((b) => b.response || (b.instructions || []).length || (b.email_count || 0) > 0);
  const rmPanel = `<div class="card" style="margin-bottom:14px"><h2 style="margin:0 0 8px">RM reactions and suggestions (${reacted.length})</h2>` +
    (reacted.length ? reacted.map((b) => `<div style="border-top:1px solid var(--line);padding:8px 0">
      <div><b>${esc(b.account_name)}</b> <span class="small muted">· ${esc(b.headline)}</span></div>
      <div class="small">${b.response ? P((RESP[b.response.action] || ["", b.response.action])[0], (RESP[b.response.action] || ["", b.response.action])[1]) + " " + (b.response.note ? esc(b.response.note) : "") + ` <span class="faint">by ${esc(b.response.by || b.rm_name || "")} · ${ago(b.response.at)}</span>` : `<span class="faint">No Accept / Hold / Reject yet</span>`}</div>
      ${(b.instructions || []).map((x) => `<div class="small" style="margin-top:4px">✎ <b>Instruction:</b> ${esc(x.text)} <span class="faint">· ${ago(x.at)}${x.done ? " · done" : ""}</span></div>`).join("")}
      <div class="small faint">Emailed to RM ${b.email_count || 0} of 10${b.last_emailed_at ? " · last " + ago(b.last_emailed_at) : ""}</div></div>`).join("") : `<p class="muted small">No RM has replied yet. Replies from the email buttons (Accept, Hold, Reject, Instruction) show here.</p>`) + `</div>`;
  return head("Lead management", "One lead per contact (no duplicates), with full activity history. Moving a lead to Qualified prepares the sales handover automatically.",
    `<a class="btn" href="/api/export/lead.csv">Export CSV</a>`) + rmPanel +
    (leads.length ? `<div class="kanban">${stages.map((st) => `<div class="col"><h3>${st} · ${leads.filter((l) => l.status === st).length}</h3>
      ${leads.filter((l) => l.status === st).map((l) => `<div class="item" data-act="openlead" data-id="${l.id}"><b>${esc(l.contact_name)}</b><div class="small muted">${esc(l.contact_title || "")}</div>
        <div class="small">${esc(l.account_name)}</div><div class="row small" style="margin-top:4px">${tierPill(l.tier)} <span class="faint">${esc(l.response_status)}</span></div>
        ${l.rm_response ? `<div class="small" style="margin-top:4px">${P(l.rm_response.action === "actioned" ? "ok" : l.rm_response.action === "rejected" ? "bad" : "warn", "RM: " + l.rm_response.label)} <span class="faint">${ago(l.rm_response.at)}</span></div>` : ""}${l.follow_up_date ? `<div class="small faint">Follow up ${esc(l.follow_up_date)}</div>` : ""}</div>`).join("")}</div>`).join("")}</div>`
      : emptyCard("No leads yet", "Leads are created when outreach to a contact is approved, or from a contact's page."));
};

// ---------- Module 11: handover
PAGES.handover = async () => {
  const [hs, mem] = await Promise.all([records("handover", { limit: 300 }), api("/api/delivery/members")]);
  const order = { pending: 0, needs_qualification: 1, accepted: 2, rejected: 3 };
  hs.sort((a, b) => order[a.status] - order[b.status] || b.created_at - a.created_at);
  return head("Sales handover", "When a lead becomes sales-qualified, the full card is compiled for the seller to accept, reject or send back.") +
    (hs.length ? hs.map((h) => {
      const ov = h.account_overview || {};
      return `<div class="card"><div class="row between"><div><h2 style="margin:0">${esc(h.contact_name)} · <a href="#/account/${h.account_id}">${esc(h.account_name)}</a></h2>
        <div class="small muted">${tierPill(ov.tier)} score ${ov.score ?? "—"} · ${esc(ov.sla || "")} · ${bandPill(ov.confidence_band)}</div></div>
        <div class="row">${h.approval ? P("ok", "✓ Approved by EvolvWorks team") : P("warn", "Awaiting EvolvWorks approval")}${P(h.status === "accepted" ? "ok" : h.status === "rejected" ? "bad" : "warn", h.status.replace("_", " "))}</div></div>${h.approval ? `<div class="small faint" style="margin-top:4px">Approved by ${esc(h.approval.by)} ${ago(h.approval.at)}: ${esc(h.approval.note)}</div>` : ""}
      <div class="grid g2" style="margin-top:12px">
        <div><h3>Buying signals</h3>${(h.signals || []).map((s) => `<div class="small">• ${ext(s.url, s.title)} <span class="faint">${esc(s.publisher)}, ${fmtDate(s.date)} · ${esc(s.confidence || "")}</span></div>`).join("") || '<p class="muted small">None</p>'}
          <h3 style="margin-top:10px">Opportunity</h3>${h.opportunity ? `<div class="small">${oppPill(h.opportunity.status)} ${esc(h.opportunity.relevant_offer)}: ${esc(h.opportunity.why_it_matters)}<div class="faint">${esc(h.opportunity.rationale)}</div></div>` : '<p class="muted small">None</p>'}
          <h3 style="margin-top:10px">Contacts</h3>${(h.contacts || []).map((c) => `<div class="small">• <b>${esc(c.name)}</b>, ${esc(c.title)} (${roleLabel(c.role)}) ${c.verified ? P("ok", "verified") : P("warn", "unverified")} ${c.email ? esc(c.email) : ""} ${c.source_url ? ext(c.source_url, "source") : ""}</div>`).join("")}</div>
        <div><h3>Recommended approach</h3><div class="infer small">${esc(h.recommended_approach)}</div>
          <h3 style="margin-top:10px">Discovery questions</h3><ol class="small" style="margin:0;padding-left:18px">${(h.discovery_questions || []).map((q) => `<li>${esc(q)}</li>`).join("")}</ol>
          ${(h.risks || []).length ? `<h3 style="margin-top:10px">Risks</h3><div class="small">${h.risks.map(esc).join(" · ")}</div>` : ""}
          ${(h.unverified_items || []).length ? `<h3 style="margin-top:10px">Still unverified</h3><div class="small" style="color:var(--warn)">${h.unverified_items.map(esc).join(" · ")}</div>` : ""}</div></div>
      <details style="margin-top:10px"><summary>Outreach and engagement history (${(h.outreach_history || []).length + (h.engagement_history || []).length})</summary>
        <div class="small">${(h.outreach_history || []).map((o) => `<div>• ${esc(o.contact)} step ${o.step} ${esc(o.channel)}: ${esc(o.status)} ${o.reply ? "· reply: " + esc(o.reply) : ""}</div>`).join("")}
        ${(h.engagement_history || []).map((e) => `<div>• ${fmtDate(e.at)} ${esc(e.type)}: ${esc(e.note)} <span class="faint">(${esc(e.by)})</span></div>`).join("")}</div></details>
      ${h.decision_note ? `<p class="small" style="margin-top:8px"><b>Sales note:</b> ${esc(h.decision_note)} <span class="faint">(${esc(h.decided_by || "")})</span></p>` : ""}
      ${can("approve") && h.status === "pending" ? `<div class="row" style="margin-top:10px">${mem.smtp ? `<button class="btn primary" data-act="emailhandover" data-id="${h.id}">✓ Verify &amp; email to RM</button><span class="small faint">The RM gets this card by email with Accept / Hold / Reject buttons; the answer updates this lead.</span>` : `<button class="btn" disabled title="Email sending is not set up yet">✉ Verify &amp; email to RM · email setup pending</button><span class="small faint">Available once email sending is configured. Sales can still Accept, Request more qualification or Reject below.</span>`}</div>` : ""}
      ${can("sales") && h.status !== "accepted" ? `<div class="row" style="margin-top:10px"><button class="btn sm ok" data-act="decide" data-id="${h.id}" data-v="accepted">Accept</button><button class="btn sm" data-act="decide" data-id="${h.id}" data-v="needs_qualification">Request more qualification</button><button class="btn sm bad" data-act="decide" data-id="${h.id}" data-v="rejected">Reject</button></div>` : ""}
    </div>`;
    }).join("") : emptyCard("No handovers yet", "Move a lead to “Qualified” on the Leads board to prepare its handover card."));
};

// ---------- Human approval: the EvolvWorks team checks every outcome before it reaches a client RM or prospect
PAGES.approvals = async () => {
  const [q, mem] = await Promise.all([api("/api/approvals" + cq("?")), api("/api/delivery/members")]);
  S.cache.members = mem.members;
  const total = q.briefs.length + q.messages.length + q.handovers.length;
  const sec = (title, n, sub, body) => `<div class="card"><div class="row between"><h2 style="margin:0">${title} <span class="pill ${n ? "warn" : "ok"}">${n ? n + " waiting" : "all approved"}</span></h2></div><p class="small muted" style="margin:4px 0 10px">${sub}</p>${body}</div>`;
  const rmName = (id) => { const m = mem.members.find((x) => x.id === id); return m ? (m.name || m.email) : "no RM assigned"; };
  const weekly = q.allocation_mode === "weekly";
  return head("Human approval · EvolvWorks team", "AI agents and analysts prepare the work; the EvolvWorks team checks and approves every outcome before it reaches a client RM or a prospect.",
    can("approve") ? "" : `<span class="pill">Read only (${S.me.tenant.role}). Approvals need the admin or owner role.</span>`) +
    `<div class="grid g4" style="margin-bottom:12px">
      <div class="card kpi"><div class="l">Waiting for approval</div><div class="v">${total}</div></div>
      <div class="card kpi"><div class="l">Intelligence briefs</div><div class="v">${q.briefs.length}</div></div>
      <div class="card kpi"><div class="l">Outreach messages</div><div class="v">${q.messages.length}</div></div>
      <div class="card kpi"><div class="l">Handover cards</div><div class="v">${q.handovers.length}</div></div></div>
    ${q.unverified_signals.length || q.unverified_contacts.length ? `<div class="banner">${q.unverified_signals.length} signal(s) and ${q.unverified_contacts.length} contact(s) are not verified yet. <a href="#/signals">Signals</a> · <a href="#/people">Decision makers</a></div>` : `<div class="banner info">Every signal and decision maker in this market is verified by a person.</div>`}` +
    `<div class="flow" style="margin:0 0 14px">${["Stage 1 · EvolvWorks review: score, open every link, check contacts", weekly ? "Allocate to an RM in the weekly review (" + q.next_meeting + ")" : "Release to RM (or don’t push)", "Stage 2 · RM decides: Accept · Hold · Reject", "Outreach: EvolvWorks helps, or RM does it"].map((x, i) => `<div class="step" style="${i === 0 ? "border-color:var(--accent)" : ""}"><div class="l">${i === 0 ? "You are here" : "Then"}</div><div style="font-weight:600;font-size:13px">${x}</div></div>`).join('<div class="faint" style="align-self:center">›</div>')}</div>` +
    `<div class="banner info">RM allocation: <b>${weekly ? "weekly review" : "live"}</b>. ${weekly ? `Approved items wait for the weekly allocation meeting (next: ${esc(q.next_meeting)}), where each one is given to an RM.` : "The reviewer picks the RM when releasing."} ${q.awaiting_allocation ? `<b>${q.awaiting_allocation}</b> approved item(s) waiting for allocation. ` : ""}<a href="#/allocation">RM allocation →</a></div>` +
    sec("1. Intelligence briefs → RM (stage 1: EvolvWorks quality check)", q.briefs.length, "Ranked by score. Check the score and its reasons, open every source link (Check links), then release to the RM or hold it back. This is EvolvWorks quality control, separate from the RM's business decision.",
      (q.briefs.length ? q.briefs.map((b) => `<div style="border:1px solid var(--line);border-radius:10px;padding:12px;margin-bottom:10px">
        <div class="row between"><div><b>${esc(b.account_name)}</b> <span class="small muted">· ${esc(b.headline)}</span></div><div class="row">${tierPill(b.tier)}<span class="pill acc">Score ${b.score ?? "—"}/100</span></div></div>
        ${b.gate ? `<div class="small" style="color:var(--warn);margin-top:4px">${esc(b.gate)}</div>` : ""}
        <div class="grid g2 small" style="margin-top:8px">
          <div><b>Why this score</b>${(b.score_breakdown || []).map((x) => `<div class="muted">${esc(x.label)}: <b>${x.points}</b> · ${esc(x.reason)}</div>`).join("")}</div>
          <div><b>Sources</b> ${b.links_checked_at ? `<span class="faint">(checked ${ago(b.links_checked_at)} by ${esc(b.links_checked_by || "")})</span>` : `<span class="faint">(links not checked yet)</span>`}
            ${(b.sources || []).map((x) => `<div>${x.link_status === "ok" ? "✅" : x.link_status === "broken" ? "❌" : x.link_status ? "⚠️" : "•"} ${ext(x.url, x.title)} ${x.link_status && x.link_status !== "ok" ? `<span class="faint">${esc(x.link_status)}</span>` : ""}</div>`).join("")}
            <div style="margin-top:4px"><b>Contacts:</b> ${(b.contacts || []).map((c) => esc(c.name) + (c.profile_url ? " (LinkedIn ✓)" : "")).join(", ") || "none"}</div></div></div>
        ${can("approve") ? `<div class="row" style="margin-top:10px"><button class="btn sm" data-act="checklinks" data-id="${b.id}">Check links</button>
          ${weekly ? `<button class="btn sm ok" data-act="approveqc" data-id="${b.id}">✓ Approve for the allocation meeting</button>` : ""}
          <button class="btn sm bad" data-act="withhold" data-id="${b.id}">Don’t push</button><a class="btn sm" href="#/review">Edit text</a></div>` : ""}</div>`).join("") : '<p class="muted small">Nothing waiting.</p>') +
      `<div class="row" style="margin-top:6px"><span class="small muted">Email the RM will receive:</span><a class="btn sm" href="/api/newsletters/preview?style=rich${cq("&")}" target="_blank" rel="noopener">Preview · rich design ↗</a><a class="btn sm" href="/api/newsletters/preview?style=simple${cq("&")}" target="_blank" rel="noopener">Preview · simple design ↗</a>${can("approve") ? `<button class="btn sm" data-act="sharepreview" data-v="rich">Share link · rich</button><button class="btn sm" data-act="sharepreview" data-v="simple">Share link · simple</button>` : ""}</div>` +
      (q.withheld.length ? `<details style="margin-top:8px"><summary>${q.withheld.length} held back (not pushed to the RM)</summary>${q.withheld.map((b) => `<div class="small" style="padding:4px 0"><b>${esc(b.account_name)}</b>: ${esc(b.withheld_note || "")} ${""}</div>`).join("")}</details>` : "")) +
    sec("2. Outreach messages → prospects", q.messages.length, "Approve each message before it can be sent. Edits are made on the Outreach page and need approval again.",
      q.messages.length ? `<table><tr><th>To</th><th>Step</th><th>Message</th><th></th></tr>${q.messages.slice(0, 40).map((m) => `<tr><td><b>${esc(m.contact_name)}</b><div class="small muted">${esc(m.account_name)}</div></td><td class="small">${m.n} · ${esc(m.channel)}</td>
        <td class="small">${m.subject ? `<b>${esc(m.subject)}</b><br>` : ""}${esc(m.body.slice(0, 160))}${m.body.length > 160 ? "…" : ""}</td>
        <td><div class="row">${can("approve") ? `<button class="btn sm ok" data-act="approvestep" data-id="${m.sequence_id}" data-n="${m.n}">✓ Approve</button>` : ""}</div></td></tr>`).join("")}</table>${q.messages.length > 40 ? `<p class="small faint">Showing 40 of ${q.messages.length}.</p>` : ""}` : '<p class="muted small">Nothing waiting.</p>') +
    sec("3. Sales handover cards → sales", q.handovers.length, "Check the card (sources, contacts, approach) before sales acts on it. Approved cards appear as approved on the Sales handover page.",
      q.handovers.length ? `<table><tr><th>Lead</th><th>Card</th><th></th></tr>${q.handovers.map((h) => `<tr><td><b>${esc(h.contact_name)}</b><div class="small muted">${esc(h.account_name)}</div></td>
        <td class="small">${(h.signals || []).length} signals · ${(h.contacts || []).length} contacts · ${(h.discovery_questions || []).length} questions<div class="faint">${esc((h.recommended_approach || "").slice(0, 140))}…</div></td>
        <td><div class="row">${can("approve") ? `<button class="btn sm ok" data-act="approvehandover" data-id="${h.id}">✓ Approve card</button>` : ""}<a class="btn sm" href="#/handover">Open</a></div></td></tr>`).join("")}</table>` : '<p class="muted small">Nothing waiting.</p>') +
    `<div class="card"><h2>Recent approvals</h2>${q.approved_recent.length ? q.approved_recent.map((x) => `<div class="small" style="padding:3px 0">${new Date(x.at * 1000).toLocaleString()} · <b>${esc(x.user_email)}</b> · ${esc(x.action.replace(/_/g, " "))} ${esc(x.kind || "")}</div>`).join("") : '<p class="muted small">None yet.</p>'}</div>`;
};

// ---------- Intelligence delivery: AI discovers → person validates → released to RM → RM responds → tracked
const BRIEF_STATUS = { draft: ["warn", "Awaiting review"], approved: ["info", "Approved · awaiting RM allocation"], released: ["acc", "Released to RM"], delivered: ["info", "Emailed"], actioned: ["ok", "Accepted"], parked: ["warn", "On hold"], rejected: ["bad", "Rejected"] };
const briefPill = (s) => P((BRIEF_STATUS[s] || ["", s])[0], (BRIEF_STATUS[s] || ["", s])[1]);
function flowStrip() {
  const steps = ["AI agents discover", "Person validates", "Reviewer releases", "RM inbox / email", "RM: Accept · Hold · Reject", "Back to the tracker"];
  return `<div class="flow" style="margin-bottom:14px">${steps.map((s, i) => `<div class="step"><div class="l">Step ${i + 1}</div><div style="font-weight:600;font-size:13px">${s}</div></div>`).join('<div class="faint" style="align-self:center">›</div>')}</div>`;
}
function briefBody(b) {
  return `<div class="grid g2" style="margin-top:10px">
    <div class="small"><div class="facts"><div class="tag-fact">What happened</div>${esc(b.what_happened)}</div>
      <div class="infer" style="margin-top:8px"><div class="tag-inf">Why it matters · suggested next step</div>${esc(b.why_it_matters)}<div style="margin-top:4px"><b>Next:</b> ${esc(b.recommended_action)}</div></div></div>
    <div class="small"><b>Who to talk to</b>${(b.contacts || []).map((c) => `<div>• <b>${esc(c.name)}</b>, ${esc(c.title)} ${P("ok", "verified")} ${c.profile_url ? ext(c.profile_url, "LinkedIn") : ""}</div>`).join("") || '<div class="faint">No verified contact yet</div>'}
      ${(b.discovery_questions || []).length ? `<div style="margin-top:8px"><b>First-call questions</b><ol style="margin:2px 0;padding-left:18px">${b.discovery_questions.slice(0, 5).map((q) => `<li>${esc(q)}</li>`).join("")}</ol></div>` : ""}
      <div style="margin-top:8px"><b>How we know this</b> <span class="muted">${esc(b.how_we_know)}</span></div>
      ${(b.sources || []).map((s) => `<div>• ${ext(s.url, s.title)} <span class="faint">${esc(s.publisher)}, ${fmtDate(s.date)}</span> ${s.verified ? P("ok", "verified") : P("warn", "not verified")} ${s.link_status === "works" ? P("ok", "link works") : s.link_status === "broken" ? P("bad", "link broken") : P("", "link not checked")}
        ${s.verification_note ? `<div class="faint" style="padding-left:10px">${esc(s.verified_by || "")}: ${esc(s.verification_note)}</div>` : ""}</div>`).join("")}</div></div>`;
}
const briefHead = (b) => `<div class="row between"><div><div class="small muted">${esc(b.account_name)} · ${tierPill(b.tier)} ${b.score ?? ""} · ${P("line", b.country || "Global")}</div><h2 style="margin:4px 0 0">${esc(b.headline)}</h2></div>${briefPill(b.status)}</div>`;

PAGES.review = async () => {
  const [briefs, opps, mem] = await Promise.all([records("brief", { limit: 500 }), records("opportunity", { limit: 500 }), api("/api/delivery/members")]);
  S.cache.members = mem.members;
  const have = new Set(briefs.map((b) => b.opportunity_id));
  const ready = opps.filter((o) => !have.has(o.id) && o.status !== "Not relevant" && o.status !== "Watch");
  const drafts = briefs.filter((b) => b.status === "draft"), released = briefs.filter((b) => b.status === "released" && !b.delivered_at);
  // Briefs with a LinkedIn contact go to the top; the rest keep their order.
  const hasLinkedIn = (b) => (b.contacts || []).some((c) => c.profile_url);
  drafts.sort((a, b) => Number(hasLinkedIn(b)) - Number(hasLinkedIn(a)));
  const SB = { released: ["acc", "Released"], parked: ["warn", "On hold"], rejected: ["bad", "Rejected"] };
  const sendBack = briefs.filter((b) => SB[b.status] && !b.handover_id);
  const sbCount = (st) => sendBack.filter((b) => b.status === st).length;
  const rmOpts = (sel) => `<option value="">Choose RM…</option>` + mem.members.map((m) => `<option value="${m.id}" ${sel === m.id ? "selected" : ""}>${esc(m.name || m.email)} (${esc(m.role)})</option>`).join("");
  return head("Review & release", "Human validation gate: intelligence reaches a relationship manager only after a reviewer checks and releases it.",
    `${can("write") && ready.length ? `<button class="btn" data-act="prepareall">Prepare ${ready.length} brief${ready.length === 1 ? "" : "s"}</button>` : ""}
`) +
    flowStrip() +
    (mem.smtp ? "" : `<div class="banner info">Email sending is not set up yet, so released items go to each RM's <a href="#/inbox">RM inbox</a> and the newsletter is prepared as a preview. ${can("configure") ? `<a href="#/governance/email">Set up email sending →</a>` : "An admin can set it up in Governance → Email sending."}</div>`) +
    `<h2 style="margin-top:6px">Awaiting review (${drafts.length})</h2>` +
    (drafts.length ? drafts.map((b) => `<div class="card">${briefHead(b)}
      ${can("approve") ? `<div class="grid g2" style="margin-top:10px">
        <div class="field"><label>Headline (as the RM will see it)</label><input id="h_${b.id}" value="${esc(b.headline)}"></div>
        <div class="field"><label>Send to relationship manager</label><select id="rm_${b.id}">${rmOpts(b.rm_user_id)}</select></div></div>
        <div class="field"><label>Why it matters</label><textarea id="w_${b.id}" rows="2">${esc(b.why_it_matters)}</textarea></div>
        <div class="field"><label>Suggested next step for the RM</label><textarea id="n_${b.id}" rows="2">${esc(b.recommended_action)}</textarea></div>` : ""}
      ${briefBody(b)}
      ${can("approve") ? `<div class="row" style="margin-top:12px"><button class="btn primary" data-act="releasebrief" data-id="${b.id}">✓ Validate and release to RM</button><span class="small faint">Pressing this releases the brief and emails the RM now.</span></div>` : ""}
    </div>`).join("") : emptyCard("Nothing awaiting review", ready.length ? "Click “Prepare briefs” to turn opportunities into intelligence briefs." : "New opportunities appear here once signals are found and qualified.")) +
    `<h2 style="margin-top:16px">Send back to Review & release (${sendBack.length})</h2>` +
    (sendBack.length ? `<div class="card" id="sb">
      <div class="grid g4" style="margin-bottom:12px">
        <div class="card kpi"><div class="l">Released, not emailed yet</div><div class="v">${sbCount("released")}</div></div>
        <div class="card kpi"><div class="l">On hold by RM</div><div class="v" style="color:var(--warn)">${sbCount("parked")}</div></div>
        <div class="card kpi"><div class="l">Rejected by RM</div><div class="v" style="color:var(--bad)">${sbCount("rejected")}</div></div>
        <div class="card kpi"><div class="l">Ticked to send back</div><div class="v" id="sb_n">0</div></div>
      </div>
      <div class="row between" style="margin-bottom:8px">
        <div class="row"><label class="small"><input type="checkbox" id="sb_all"> Select all shown</label>
          <select id="sb_f" style="width:auto"><option value="">All</option><option value="released">Released</option><option value="parked">On hold</option><option value="rejected">Rejected</option></select></div>
        ${can("approve") ? `<button class="btn primary" id="sb_go" data-act="returnselected" disabled>↩ Send selected back to review</button>` : ""}
      </div>
      <table><tr><th></th><th>Intelligence</th><th>RM</th><th>Status</th><th>RM answer</th><th>Email to RM</th><th>When</th></tr>
      ${sendBack.map((b) => `<tr class="sb_row" data-st="${b.status}"><td>${can("approve") ? `<input type="checkbox" class="sb_c" value="${b.id}">` : ""}</td>
        <td><b>${esc(b.account_name)}</b><div class="small muted">${esc(b.headline)}</div></td>
        <td class="small">${esc(b.rm_name || b.rm_email || "")}</td>
        <td>${P(SB[b.status][0], SB[b.status][1])}</td>
        <td class="small">${b.response ? esc(b.response.label || b.response.action || "") + (b.response.note ? `<div class="faint">${esc(b.response.note)}</div>` : "") : `<span class="faint">—</span>`}</td>
        <td class="small">${(() => { const n = b.email_count || 0; return `<div class="faint">Sent ${n} of 10${b.last_emailed_at ? " · last " + ago(b.last_emailed_at) : ""}</div>` + (can("approve") && b.status !== "rejected" ? `<button class="btn sm" data-act="sendtorm" data-id="${b.id}" ${n >= 10 ? "disabled" : ""}>${n ? "Email RM again" : "Email RM"} (${n}/10)</button>` : ""); })()}</td>
        <td class="small">${ago((b.response && b.response.at) || b.released_at)}</td></tr>`).join("")}
      </table>
      <div class="small faint" style="margin-top:8px">Nothing is emailed by this. Each item is checked again before it reaches an RM.</div></div>` : `<p class="muted small">No released, on-hold or rejected intelligence.</p>`);
};

PAGES.activity = async () => {
  const d = await api("/api/activity?limit=200");
  const rows = d.items;
  const when = (t) => new Date(t * 1000).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
  const row = (i) => {
    const redo = i.label.startsWith("Undid:");
    let status, button = "";
    if (i.reverted_at) status = P("line", "Undone by " + (i.reverted_by || "someone"));
    else if (!i.reversible) status = P("bad", "Cannot be undone");
    else status = P(redo ? "info" : "ok", redo ? "Undo applied" : "Done");
    if (!i.reverted_at) {
      button = i.reversible
        ? `<button class="btn sm" data-act="undobatch" data-id="${i.id}" data-label="${esc(i.label)}">${redo ? "↷ Redo" : "↶ Undo"}</button>`
        : `<button class="btn sm" disabled title="${esc(i.note || "")}">↶ Undo</button>`;
    }
    return `<tr><td class="small">${when(i.at)}</td><td class="small">${esc(i.actor || "system")}</td>
      <td><b>${esc(i.label)}</b>${i.note ? `<div class="small faint">${esc(i.note)}</div>` : ""}</td>
      <td class="num">${i.changes}</td><td>${status}</td><td>${button}</td></tr>`;
  };
  return head("Activity & undo", "Every change made in the app, newest first. Undo puts the items back to how they were before that action. If a later action changed the same item, undo that one first.", "") +
    (rows.length
      ? `<div class="card"><table><tr><th>When</th><th>Who</th><th>Action</th><th>Items changed</th><th>Status</th><th></th></tr>${rows.map(row).join("")}</table></div>`
      : emptyCard("Nothing yet", "Changes you make in the app appear here, with an undo button."));
};

AFTER.review = () => {
  const f = document.getElementById("sb_f"); if (!f) return;
  const rows = () => [...document.querySelectorAll(".sb_row")];
  const refresh = () => {
    const n = document.querySelectorAll(".sb_c:checked").length, go = document.getElementById("sb_go");
    document.getElementById("sb_n").textContent = n;
    if (go) { go.disabled = n === 0; go.textContent = n ? `↩ Send ${n} selected back to review` : "↩ Send selected back to review"; }
  };
  const shown = (r) => r.style.display !== "none";
  f.onchange = () => {
    rows().forEach((r) => { const on = !f.value || r.dataset.st === f.value; r.style.display = on ? "" : "none"; if (!on) { const c = r.querySelector(".sb_c"); if (c) c.checked = false; } });
    document.getElementById("sb_all").checked = false; refresh();
  };
  document.getElementById("sb_all").onchange = (e) => { rows().filter(shown).forEach((r) => { const c = r.querySelector(".sb_c"); if (c) c.checked = e.target.checked; }); refresh(); };
  document.querySelectorAll(".sb_c").forEach((c) => (c.onchange = refresh));
  refresh();
};

async function allocQueue() {
  const [a, mem] = await Promise.all([api("/api/allocation" + cq("?")), api("/api/delivery/members")]);
  S.cache.members = mem.members;
  const st = a.settings, weekly = st.allocation_mode === "weekly";
  const rmOpts = (sel) => `<option value="">Choose RM…</option>` + mem.members.map((m) => `<option value="${m.id}" ${sel === m.id ? "selected" : ""}>${esc(m.name || m.email)} (${esc(m.role)})</option>`).join("");
  const today = new Date().toISOString().slice(0, 10);
  const viaLabel = { weekly: "Weekly review", meeting: "Sales meeting", live: "Live release" };
  return allocHead("queue", can("configure") ? `<select id="al_mode" style="width:auto">${Object.entries({ live: "Mode: live allocation", weekly: "Mode: weekly review" }).map(([k, l]) => `<option value="${k}" ${st.allocation_mode === k ? "selected" : ""}>${l}</option>`).join("")}</select>
      <select id="al_day" style="width:auto" ${weekly ? "" : "disabled"}>${["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"].map((d) => `<option ${st.allocation_day === d ? "selected" : ""}>${d}</option>`).join("")}</select>` : P("line", weekly ? "Weekly review" : "Live allocation"))  +
    `<div class="grid g2" style="margin-bottom:12px">
      <div class="card ${weekly ? "" : "selected"}" style="${weekly ? "" : "border-color:var(--accent)"}"><h2>Live allocation ${weekly ? "" : P("acc", "active")}</h2><p class="small muted">The EvolvWorks reviewer picks the RM at release (Human approval → Approve &amp; release). Fastest; suits a small RM team where ownership is obvious from the account.</p></div>
      <div class="card" style="${weekly ? "border-color:var(--accent)" : ""}"><h2>Weekly review ${weekly ? P("acc", "active") : ""}</h2><p class="small muted">Stage 1 approves items without an RM. In the weekly meeting (next: <b>${esc(a.next_meeting)}</b>) the team agrees who takes each one; allocating releases it to that RM's inbox. Suits larger teams and shared accounts.</p></div></div>` +
    `<div class="card"><div class="row between"><h2 style="margin:0">Waiting for allocation <span class="pill ${a.queue.length ? "warn" : "ok"}">${a.queue.length}</span></h2>${!weekly && !a.queue.length ? '<span class="small faint">In live mode items are allocated at release, so this list is normally empty.</span>' : ""}</div>
      ${a.queue.length ? `<table style="margin-top:10px"><tr><th><input type="checkbox" id="al_all" style="width:auto" checked></th><th>Opportunity</th><th class="num">Score</th><th>Contacts</th><th>Allocate to</th></tr>
        ${a.queue.map((b) => `<tr><td><input type="checkbox" class="al_pick" data-id="${b.id}" style="width:auto" checked></td>
          <td><b>${esc(b.account_name)}</b> ${P("line", b.country || "Global")}<div class="small muted">${esc(b.headline)}</div><div class="small faint">Approved by ${esc(b.approved_by || "")} ${b.approved_at ? ago(b.approved_at) : ""}</div></td>
          <td class="num">${tierPill(b.tier)}<div><b>${b.score ?? "—"}</b></div></td>
          <td class="small">${(b.contacts || []).slice(0, 3).map((c) => esc(c.name) + (c.title ? ", " + esc(c.title) : "")).join("<br>") || "—"}</td>
          <td><select class="al_rm" data-id="${b.id}" ${can("approve") ? "" : "disabled"}>${rmOpts(b.suggested_rm)}</select>${b.suggested_rm ? '<div class="small faint">suggested: account owner</div>' : ""}</td></tr>`).join("")}</table>
        ${can("approve") ? `<div class="grid g3" style="margin-top:12px"><div class="field"><label>Meeting</label><select id="al_kind"><option value="weekly">Weekly review</option><option value="meeting">Live sales meeting</option></select></div>
          <div class="field"><label>Date</label><input type="date" id="al_date" value="${today}"></div><div class="field"><label>Attendees</label><input id="al_att" placeholder="e.g. EvolvWorks team, Head of Sales, RMs"></div></div>
          <div class="field"><label>Notes (optional)</label><textarea id="al_note" rows="2" placeholder="Decisions, owners, anything to follow up"></textarea></div>
          <button class="btn primary" data-act="allocate">Allocate selected and send to RMs</button>` : ""}` : `<p class="muted small" style="margin-top:8px">Nothing waiting.${weekly ? ' Approve items in <a href="#/approvals">Human approval</a> to add them here.' : ""}</p>`}</div>` +
    `<div class="grid g2"><div class="card"><h2>Allocation meetings</h2>${a.sessions.length ? a.sessions.map((x) => `<div style="border-bottom:1px solid var(--line);padding:8px 0"><b>${esc(viaLabel[x.mode] || x.mode)}</b> · ${esc(x.held_on)} · ${x.items.length} item(s) <span class="small faint">by ${esc(x.by)}</span>
        ${x.attendees ? `<div class="small muted">Attendees: ${esc(x.attendees)}</div>` : ""}${x.note ? `<div class="small muted">${esc(x.note)}</div>` : ""}
        <div class="small">${x.items.map((i) => `${esc(i.account_name)} → <b>${esc(i.rm)}</b>`).join(" · ")}</div></div>`).join("") : '<p class="muted small">No allocation meetings recorded yet.</p>'}</div>
      <div class="card"><h2>Recently allocated</h2>${a.recent.length ? `<table>${a.recent.map((r) => `<tr><td><b>${esc(r.account_name)}</b><div class="small faint">${esc((r.headline || "").slice(0, 70))}</div></td><td class="small">${esc(r.rm_name || r.rm_email || "")}</td><td class="small">${esc(viaLabel[r.allocated_via] || "Live release")}<div class="faint">${ago(r.released_at)}</div></td><td>${briefPill(r.status)}</td></tr>`).join("")}</table>` : '<p class="muted small">Nothing allocated yet.</p>'}</div></div>`;
};
AFTER.allocation = () => {
  const save = (b) => guard(async () => { await api("/api/delivery/settings", { method: "PUT", body: b }); toast("Allocation mode saved"); render(); });
  const m = document.getElementById("al_mode"); if (m) m.onchange = (e) => save({ allocation_mode: e.target.value });
  const d = document.getElementById("al_day"); if (d) d.onchange = (e) => save({ allocation_day: e.target.value });
  const all = document.getElementById("al_all"); if (all) all.onchange = (e) => document.querySelectorAll(".al_pick").forEach((x) => { x.checked = e.target.checked; });
};

function allocHead(tab, actions) {
  return head("RM allocation & overview", "Director view: what is waiting for each RM's decision, what each RM has decided, emails they sent and their instructions. Pick an RM to see their opportunities.", actions || "") +
    `<div class="tabs">${[["overview", "Director overview"], ["emails", "Emails to RMs"], ["queue", "Allocation queue & meetings"]].map(([k, l]) => `<a href="#/allocation/${k}" class="${tab === k ? "on" : ""}">${l}</a>`).join("")}</div>`;
}
PAGES.allocation = async () => (S.arg === "queue" ? allocQueue() : S.arg === "emails" ? rmEmails() : directorOverview());
const DSP = { prepared: ["warn", "Prepared, not sent"], sent: ["info", "Sent"], confirmed: ["ok", "RM confirmed receipt"], not_received: ["bad", "Not received: follow up"] };
async function rmEmails() {
  const d = await api("/api/dispatches" + cq("?"));
  const viaL = { app: "the app", gmail: "Gmail", outlook: "Outlook" };
  return allocHead("emails") +
    `<p class="small muted" style="margin:0 0 10px">Every email to an RM is tracked here: prepared → sent (from the app, or from Gmail / Outlook) → opened → RM confirmed receipt (or not received → follow up) → items answered. Opens are recorded when the RM clicks “View it in your browser” or any Accept / Hold / Reject button, because many email clients block tracking images.</p>` +
    (d.open_follow_ups ? `<div class="banner">${d.open_follow_ups} email(s) not received by the RM. Ask them to check junk / quarantine, or ask the client's IT to allow the sender, then resend.</div>` : "") +
    (d.smtp ? "" : `<div class="banner info">Email sending from the app is not set up, so the team sends from Gmail or Outlook: <b>Prepare email</b> → <b>Copy email</b> → paste into a new message → <b>Mark as sent</b>. ${can("configure") ? `<a href="#/governance/email">Set up sending from the app →</a>` : ""}</div>`) +
    `<div class="card"><h2>RMs</h2><table><tr><th>RM</th><th class="num">Open items</th><th class="num">Not emailed yet</th><th></th></tr>${d.rms.map((r) => `<tr><td><b>${esc(r.rm)}</b><div class="small faint">${esc(r.email)}</div></td><td class="num">${r.open_items}</td><td class="num">${r.not_emailed ? `<b style="color:var(--warn)">${r.not_emailed}</b>` : 0}</td>
      <td>${can("approve") && r.open_items ? `<div class="row"><button class="btn sm" data-act="prepdsp" data-rm="${r.rm_user_id}">Prepare email</button>${d.smtp ? `<button class="btn sm primary" data-act="prepdsp" data-rm="${r.rm_user_id}" data-send="1">Send from the app</button>` : ""}</div>` : ""}</td></tr>`).join("") || '<tr><td colspan="4" class="muted small">No RMs yet. Add them in Governance → Users &amp; roles (role: sales).</td></tr>'}</table></div>` +
    `<div class="card tablewrap"><h2>Email log</h2>${d.dispatches.length ? `<table><tr><th>RM</th><th>Opportunities</th><th>Status</th><th>Sent</th><th>Opened</th><th>Answered</th><th></th></tr>${d.dispatches.map((x) => `<tr>
      <td><b>${esc(x.rm_name || x.rm_email)}</b><div class="small faint">${esc(x.rm_email)}</div></td>
      <td class="small">${x.decisions.map((b) => `${esc(b.account)} ${briefPill(b.status)}`).join("<br>")}</td>
      <td>${P(...(DSP[x.status] || ["", x.status]))}${x.follow_up && x.follow_up.open ? `<div class="small" style="color:var(--bad)">${esc(x.follow_up.note)}</div>` : ""}</td>
      <td class="small">${x.sent_at ? `${new Date(x.sent_at * 1000).toLocaleString()}<div class="faint">via ${esc(viaL[x.via] || x.via)} by ${esc(x.sent_by)}</div>` : '<span class="faint">not yet</span>'}</td>
      <td class="small">${x.opened_at ? `${ago(x.opened_at)}${x.views ? `<div class="faint">${x.views} browser view(s)</div>` : ""}` : '<span class="faint">not yet</span>'}</td>
      <td class="num"><b>${x.answered}/${x.items}</b></td>
      <td><div class="row" style="flex-wrap:wrap;gap:4px"><a class="btn sm" href="/api/dispatches/${x.id}/html" target="_blank" rel="noopener">View</a>
        ${can("approve") ? (x.status === "prepared" ? `<button class="btn sm" data-act="copydsp" data-id="${x.id}">Copy email</button><button class="btn sm ok" data-act="sentdsp" data-id="${x.id}">Mark as sent</button>${d.smtp ? `<button class="btn sm primary" data-act="sentdsp" data-id="${x.id}" data-via="app">Send now</button>` : ""}`
          : `${x.status !== "confirmed" ? `<button class="btn sm ok" data-act="dlvdsp" data-id="${x.id}" data-o="confirmed">RM confirmed receipt</button>` : ""}${x.status !== "not_received" && x.status !== "confirmed" ? `<button class="btn sm bad" data-act="dlvdsp" data-id="${x.id}" data-o="not_received">Not received</button>` : ""}${x.status === "not_received" ? `<button class="btn sm" data-act="prepdsp" data-rm="${x.rm_user_id}">Prepare again</button>` : ""}`) : ""}</div>
        <details class="small"><summary>${(x.events || []).length} events</summary>${(x.events || []).map((e) => `<div>${new Date(e.at * 1000).toLocaleString()} · <b>${esc(e.event)}</b> · ${esc(e.by)}${e.note ? " · " + esc(e.note) : ""}</div>`).join("")}</details></td></tr>`).join("")}</table>` : '<p class="muted small">No emails to RMs yet.</p>'}</div>`;
}
async function directorOverview() {
  const [d, mem] = await Promise.all([api("/api/director" + cq("?")), api("/api/delivery/members")]);
  const first = (n) => String(n || "").trim().split(/\s+/)[0];
  const rmSel = (j) => `<select data-act-change="reassign" data-id="${j.id}" style="width:auto;font-size:12px;padding:3px 6px">${mem.members.filter((m) => m.role === "sales").map((m) => `<option value="${m.id}" ${m.id === j.rm_user_id ? "selected" : ""}>${esc(first(m.name || m.email))}</option>`).join("")}</select>`;
  const kpi = (l, v, sub, color) => `<div class="card kpi"><div class="l">${l}</div><div class="v" ${color ? `style="color:var(--${color})"` : ""}>${v}</div>${sub ? `<div class="small faint">${sub}</div>` : ""}</div>`;
  const dot = (st) => `<span title="${esc(st.label)}${st.at ? " · " + new Date(st.at * 1000).toLocaleString() : ""}" style="display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:3px;background:${st.done ? "var(--ok)" : "var(--line)"}"></span>`;
  const sentAt = (j) => (j.steps.find((x) => x.label === "Sent to RM") || {}).at;
  const daysWaiting = (j) => sentAt(j) ? Math.max(0, Math.floor((Date.now() / 1000 - sentAt(j)) / 86400)) : 0;
  // One entry per RM (sales role), with their own numbers
  const rms = mem.members.filter((m) => m.role === "sales").map((m) => {
    const js = d.journeys.filter((j) => j.rm_user_id === m.id && j.released);
    const pending = js.filter((j) => j.status === "released" || j.status === "delivered");
    const c = (st) => js.filter((j) => j.status === st).length;
    return { id: m.id, name: first(m.name || m.email), email: m.email, js, pending, accepted: c("actioned"), on_hold: c("parked"), rejected: c("rejected"),
      opened: js.filter((j) => (j.steps.find((x) => x.label === "Opened") || {}).done).length, emails: js.reduce((a, j) => a + j.rm_emails.length, 0),
      ins_open: js.reduce((a, j) => a + j.instructions.filter((x) => !x.done).length, 0), oldest: pending.length ? Math.max(...pending.map(daysWaiting)) : 0 };
  });
  if (!rms.length) return allocHead("overview") + emptyCard("No RMs yet", "Add RMs in Governance → Users & roles (role: sales).");
  let sel = rms.find((r) => r.id === S.filters.dirRm) || rms.slice().sort((a, b) => b.pending.length - a.pending.length)[0];
  const r = sel, done = r.accepted + r.on_hold + r.rejected;
  const card = (x) => `<div class="card kpi" data-act="pickrm" data-id="${x.id}" style="cursor:pointer;${x.id === r.id ? "border-color:var(--accent);box-shadow:0 0 0 2px var(--accent-soft, rgba(98,54,224,.15))" : ""}">
      <div class="l" style="font-size:14px;color:var(--text)"><b>${esc(x.name)}</b></div>
      <div class="v" style="color:var(--${x.pending.length ? "warn" : "ok"})">${x.pending.length}</div><div class="small">decision${x.pending.length === 1 ? "" : "s"} pending${x.oldest ? ` · oldest ${x.oldest} day${x.oldest === 1 ? "" : "s"}` : ""}</div>
      <div class="small faint" style="margin-top:4px">${x.accepted + x.on_hold + x.rejected} decided of ${x.js.length} · ${x.emails} email${x.emails === 1 ? "" : "s"} sent</div></div>`;
  const rows = r.js.slice().sort((a, b) => ((b.status === "released" || b.status === "delivered") - (a.status === "released" || a.status === "delivered")) || daysWaiting(b) - daysWaiting(a));
  return allocHead("overview", `<a class="btn" href="#/tracker">Intelligence tracker</a>`) +
    `<div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px;margin-bottom:14px">${rms.map(card).join("")}</div>` +
    `<div class="card" style="margin-bottom:12px"><div class="row between"><h2 style="margin:0">${esc(r.name)} <span class="small faint" style="font-weight:400">${esc(r.email)}</span></h2><a class="btn sm" href="#/allocation/emails">Emails to ${esc(r.name)}</a></div>
      <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-top:10px">
        ${kpi("Pending decisions", r.pending.length, r.oldest ? `oldest waiting ${r.oldest} day${r.oldest === 1 ? "" : "s"}` : "none waiting", r.pending.length ? "warn" : "ok")}
        ${kpi("Decided", done, `of ${r.js.length} received`)}${kpi("Accepted", r.accepted, "", "ok")}${kpi("On hold", r.on_hold, "", "warn")}${kpi("Rejected", r.rejected, "", "bad")}
        ${kpi("Opened", r.opened, `of ${r.js.length}`)}${kpi("Emails sent by RM", r.emails)}${kpi("Instructions open", r.ins_open, "", r.ins_open ? "warn" : "")}</div></div>` +
    `<div class="card tablewrap"><h2>${esc(r.name)}'s opportunities</h2><p class="small muted" style="margin:0 0 8px">Pending decisions first. Dots: found &amp; verified · links checked · approved · sent to RM · opened · RM decision · action taken.</p>
      ${rows.length ? `<table><tr><th>Opportunity</th><th class="num">Score</th><th>Status</th><th>Waiting</th><th>RM decision</th><th>Emails sent by RM</th><th>Instructions</th>${can("approve") ? "<th>Reassign</th>" : ""}</tr>
      ${rows.map((j) => { const pend = j.status === "released" || j.status === "delivered"; return `<tr><td><a href="#/account/${j.account_id}"><b>${esc(j.account_name)}</b></a><div class="small faint">${esc((j.headline || "").slice(0, 80))}</div></td>
        <td class="num">${tierPill(j.tier)}<div><b>${j.score ?? "—"}</b></div></td>
        <td style="white-space:nowrap">${j.steps.map(dot).join("")}<div>${pend ? P("warn", "Decision pending") : briefPill(j.status)}</div></td>
        <td class="small">${pend ? `<b style="color:var(--warn)">${daysWaiting(j)} day${daysWaiting(j) === 1 ? "" : "s"}</b><div class="faint">sent ${ago(sentAt(j))}</div>` : "—"}</td>
        <td class="small">${j.decision ? `<b>${esc(j.decision.label)}</b>${j.decision.detail ? " · " + esc(j.decision.detail) : ""}${j.decision.outreach ? `<div>${esc(j.decision.outreach)}</div>` : ""}${j.decision.note ? `<div class="faint">“${esc(j.decision.note)}”</div>` : ""}<div class="faint">via ${esc(j.decision.via)}, ${ago(j.decision.at)}</div>` : '<span class="faint">—</span>'}</td>
        <td class="small">${j.rm_emails.length ? j.rm_emails.map((m) => `<div>✉ ${m.to ? "to " + esc(m.to) + ", " : ""}${ago(m.at)}</div>`).join("") : '<span class="faint">—</span>'}</td>
        <td class="small">${j.instructions.length ? j.instructions.map((x, i) => `<div style="margin-bottom:4px">${x.done ? "✅" : "🟠"} ${esc(x.text)} <span class="faint">${ago(x.at)}</span>${!x.done && can("approve") ? ` <button class="btn sm" data-act="insdone" data-id="${j.id}" data-i="${i}">Mark done</button>` : ""}</div>`).join("") : '<span class="faint">—</span>'}</td>
        ${can("approve") ? `<td>${rmSel(j)}</td>` : ""}</tr>`; }).join("")}</table>` : `<p class="muted small">Nothing sent to ${esc(r.name)} yet.</p>`}</div>`;
}

PAGES.inbox = async () => {
  const f = S.filters.inbox || (S.filters.inbox = { who: can("approve") ? "all" : "me", st: "open" });
  const r = await api("/api/inbox" + cq("?") + (f.who === "me" ? (S.country ? "&" : "?") + "mine=1" : ""));
  S.cache.rejectReasons = r.reject_reasons; S.cache.confirmations = r.confirmations; S.cache.outreachModes = r.outreach_modes;
  let items = r.items;
  if (f.st === "open") items = items.filter((b) => ["released", "delivered"].includes(b.status));
  else if (f.st) items = items.filter((b) => b.status === f.st);
  items.sort((a, b) => (b.score || 0) - (a.score || 0));
  const nl = await records("newsletter", { limit: 5 });
  return head("RM inbox", "What the relationship manager reads: the opportunity, why it matters, who to contact, a ready-to-use email, and three actions.",
    `${r.rm_view ? "" : `<select id="fi_who" style="width:auto"><option value="all" ${f.who === "all" ? "selected" : ""}>All RMs (EvolvWorks view)</option><option value="me" ${f.who === "me" ? "selected" : ""}>Assigned to me (RM view)</option></select>`}
     <select id="fi_st" style="width:auto">${[["open", "Waiting for my decision"], ["actioned", "Accepted"], ["parked", "On hold"], ["rejected", "Rejected"], ["", "All"]].map(([v, l]) => `<option value="${v}" ${f.st === v ? "selected" : ""}>${l}</option>`).join("")}</select>
     <a class="btn" href="/api/newsletters/preview?style=rich${cq("&")}" target="_blank" rel="noopener">Email preview ↗</a>`) +
    `<div class="flow" style="margin-bottom:14px">${["EvolvWorks team checked & released", "You read it here or by email", "Accept · Hold · Reject", "If accepted: EvolvWorks helps with outreach, or you do it", "Tracked for management"].map((x, i) => `<div class="step"><div class="l">Step ${i + 1}</div><div style="font-weight:600;font-size:13px">${x}</div></div>`).join('<div class="faint" style="align-self:center">›</div>')}</div>` +
    (items.length ? items.map((b) => inboxCard(b)).join("") : emptyCard("Nothing waiting", f.st === "open" ? "No opportunities are waiting for your decision." : "Nothing matches this filter."));
};
function inboxCard(b) {
  const t = b.email_template || {}, c = (b.contacts || [])[0] || {};
  const mailto = `mailto:${encodeURIComponent(t.email || "")}?subject=${encodeURIComponent(t.subject || "")}&body=${encodeURIComponent(t.body || "")}`;
  const resp = b.response;
  return `<div class="card">
    <div class="row between"><div><div class="small muted">${esc(b.account_name)} · ${P("line", b.country || "Singapore")} · released ${ago(b.released_at)} by ${esc(b.reviewer || "")}${b.opened_at ? " · opened " + ago(b.opened_at) : ""}${b.resurfaced ? " · back from hold" : ""}</div>
      <h2 style="margin:4px 0 0">${esc(b.headline)}</h2></div>
      <div class="row">${tierPill(b.tier)}<span class="pill acc">Score ${b.score ?? "—"}/100</span>${briefPill(b.status)}</div></div>
    ${(b.score_breakdown || []).length ? `<details style="margin-top:6px"><summary>Why this score</summary><table class="breakdown">${b.score_breakdown.map((x) => `<tr><td class="small"><b>${esc(x.label)}</b> <span class="faint">(${x.weight}%)</span><div class="muted">${esc(x.reason)}</div></td><td class="num small">${x.points}</td></tr>`).join("")}</table></details>` : ""}
    <div class="grid g2" style="margin-top:12px">
      <div class="small">
        <div class="facts"><div class="tag-fact">The opportunity</div>${esc(b.what_happened)}</div>
        <div class="infer" style="margin-top:8px"><div class="tag-inf">Why it matters · next step</div>${esc(b.why_it_matters)}<div style="margin-top:4px"><b>Next:</b> ${esc(b.recommended_action)}</div></div>
        <div style="margin-top:10px"><b>Further reading</b>${(b.sources || []).map((x) => `<div>• ${ext(x.url, x.title)} <span class="faint">${esc(x.publisher)}, ${fmtDate(x.date)}</span>${x.link_status && x.link_status !== "ok" ? " " + P(x.link_status === "broken" ? "bad" : "warn", x.link_status) : ""}</div>`).join("")}</div>
        <div class="faint" style="margin-top:6px">How we know this: ${esc(b.how_we_know)}</div>
      </div>
      <div class="small">
        <div class="card" style="padding:12px;background:var(--panel-2)"><div class="tag-fact" style="color:var(--accent)">Who to contact</div>
          ${(b.contacts || []).map((p, i) => `<div style="margin-top:6px"><b style="font-size:14px">${esc(p.name)}</b> ${i === 0 ? P("acc", "primary") : ""} ${P("ok", "verified")}<div class="muted">${esc(p.title)}</div>
            <div class="row" style="margin-top:4px">${p.profile_url ? `<a class="btn sm" href="${esc(p.profile_url)}" target="_blank" rel="noopener">LinkedIn profile ↗</a>` : `<span class="faint">LinkedIn not confirmed</span>`}
            ${p.email ? `<a class="btn sm" href="mailto:${esc(p.email)}">${esc(p.email)}</a>` : `<span class="faint">verified email pending</span>`}</div></div>`).join("") || '<span class="faint">No verified contact yet</span>'}</div>
        <div class="card" style="padding:12px;margin-top:8px"><div class="tag-inf">Ready-to-use email${t.from_sequence ? " (from the approved sequence)" : ""}</div>
          <div style="margin:6px 0"><b>To:</b> ${esc(t.to_name || "")}${t.to_title ? ", " + esc(t.to_title) : ""}</div>
          <div><b>Subject:</b> ${esc(t.subject || "")}</div><div class="msg" style="margin-top:6px">${esc(t.body || "")}</div>
          <div class="row" style="margin-top:8px"><a class="btn sm primary" href="${mailto}">Open in my email</a><button class="btn sm" data-act="copytpl" data-id="${b.id}">Copy email</button>${(b.rm_user_id === S.me.user.id || can("approve")) ? `<button class="btn sm ok" data-act="emailsent" data-id="${b.id}" data-to="${esc(t.to_name || "")}">✓ I sent this email</button>` : ""}</div>
          ${(b.rm_emails || []).map((m) => `<div class="small" style="margin-top:4px;color:var(--ok)">✉ Sent${m.to ? " to " + esc(m.to) : ""} ${ago(m.at)} by ${esc(m.by)}${m.note ? ": " + esc(m.note) : ""}</div>`).join("")}</div>
      </div></div>
    ${resp ? `<div class="banner ${b.status === "actioned" ? "info" : ""}" style="margin:12px 0 0"><b>${ACT_LABEL[resp.action]}</b> by ${esc(resp.by)} via ${esc(resp.via)} ${ago(resp.at)}${resp.confirmation_label ? " · " + esc(resp.confirmation_label) : ""}${resp.outreach_label ? " · " + esc(resp.outreach_label) : ""}${resp.reason_label ? " · " + esc(resp.reason_label) : ""}${resp.park_until ? " · until " + fmtDate(resp.park_until) : ""}${resp.note ? ": " + esc(resp.note) : ""}${b.outreach && b.outreach.mode === "evolvworks" ? ` · <a href="#/outreach">see outreach</a>` : ""}</div>` : ""}
    ${(b.rm_user_id === S.me.user.id || can("approve")) ? `<div class="row" style="margin-top:12px">
      <button class="btn ok" data-act="rmrespond" data-id="${b.id}" data-v="actioned">✓ Accept</button>
      <button class="btn" data-act="rmrespond" data-id="${b.id}" data-v="parked">Hold</button>
      <button class="btn bad" data-act="rmrespond" data-id="${b.id}" data-v="rejected">Reject</button>
      <button class="btn" data-act="rminstruct" data-id="${b.id}">✎ Instruction to EvolvWorks</button>
      <span class="small faint">One click: no note needed unless you want to add one.</span></div>` : ""}
    ${(b.instructions || []).length ? `<div class="small" style="margin-top:8px"><b>Your instructions to EvolvWorks</b>${b.instructions.map((x) => `<div>${x.done ? "✅ done" : "🟠 open"} · ${esc(x.text)} <span class="faint">${ago(x.at)}</span></div>`).join("")}</div>` : ""}
  </div>`;
}
AFTER.inbox = () => {
  const w = document.getElementById("fi_who"); if (w) w.onchange = (e) => { S.filters.inbox.who = e.target.value; render(); };
  document.getElementById("fi_st").onchange = (e) => { S.filters.inbox.st = e.target.value; render(); };
};
const ACT_LABEL = { actioned: "✓ Accepted", parked: "On hold", rejected: "Rejected" };

PAGES.tracker = async () => {
  const f = S.filters.tracker || (S.filters.tracker = { view: "all", st: "" });
  const t = await api("/api/tracker" + cq("?") + (f.view === "me" ? (S.country ? "&" : "?") + "rm=me" : ""));
  const c = t.counts, shared = c.released + c.delivered + c.actioned + c.parked + c.rejected, decided = c.actioned + c.parked + c.rejected;
  let items = t.items; if (f.st) items = items.filter((i) => i.status === f.st);
  const outPill = (o) => !o ? "" : P(o.mode === "evolvworks" ? "acc" : "info", o.mode === "evolvworks" ? "EvolvWorks outreach" : "RM doing outreach");
  return head("Intelligence tracker", t.rm_view ? "Your opportunities: what you received and what you did with them." : "Accountability view: what was shared with each RM, what they decided, and what happened next.",
    `${S.me.tenant.role === "sales" ? "" : `<select id="ft_v" style="width:auto"><option value="all" ${f.view === "all" ? "selected" : ""}>Whole pipeline (EvolvWorks internal)</option><option value="me" ${f.view === "me" ? "selected" : ""}>My opportunities (RM view)</option></select>`}
     <select id="ft_s" style="width:auto"><option value="">All statuses</option>${Object.entries(BRIEF_STATUS).map(([k, v]) => `<option value="${k}" ${f.st === k ? "selected" : ""}>${v[1]}</option>`).join("")}<option value="withheld" ${f.st === "withheld" ? "selected" : ""}>Not pushed</option></select>`) +
    `<div class="grid g4" style="margin-bottom:12px">
      <div class="card kpi"><div class="l">Shared with RMs</div><div class="v">${shared}</div><div class="small faint">${c.opened} opened · ${shared - decided} waiting for a decision</div></div>
      <div class="card kpi"><div class="l">Accepted</div><div class="v" style="color:var(--ok)">${c.actioned}</div><div class="small faint">${Object.entries(t.confirmations).map(([k, v]) => esc(k) + ": " + v).join(" · ") || "—"}</div></div>
      <div class="card kpi"><div class="l">On hold</div><div class="v" style="color:var(--warn)">${c.parked}</div></div>
      <div class="card kpi"><div class="l">Rejected</div><div class="v" style="color:var(--bad)">${c.rejected}</div><div class="small faint">${Object.entries(t.reject_reasons).map(([k, v]) => esc(k) + ": " + v).join(" · ")}</div></div></div>
    <div class="grid g4" style="margin-bottom:12px">
      <div class="card kpi"><div class="l">Outreach: EvolvWorks helping</div><div class="v">${c.outreach_evolvworks}</div></div>
      <div class="card kpi"><div class="l">Outreach: RM doing it</div><div class="v">${c.outreach_self}</div></div>
      <div class="card kpi"><div class="l">Awaiting EvolvWorks review</div><div class="v">${c.draft}</div><div class="small faint">${c.approved ? `${c.approved} approved, awaiting <a href="#/allocation">RM allocation</a>` : `<a href="#/approvals">Human approval →</a>`}</div></div>
      <div class="card kpi"><div class="l">Not pushed (held back)</div><div class="v">${c.withheld}</div></div></div>
    <div class="card tablewrap" style="margin-bottom:12px"><h2>By relationship manager</h2>${t.rms.length ? `<table><tr><th>RM</th><th class="num">Shared</th><th class="num">Opened</th><th class="num">Accepted</th><th class="num">On hold</th><th class="num">Rejected</th><th class="num">Waiting</th><th class="num">EvolvWorks outreach</th><th class="num">RM outreach</th><th class="num">Response rate</th><th class="num">Avg response</th></tr>
      ${t.rms.map((r) => `<tr><td><b>${esc(r.rm)}</b><div class="small faint">${esc(r.email)}</div></td><td class="num">${r.received}</td><td class="num">${r.opened}</td><td class="num">${r.actioned}</td><td class="num">${r.parked}</td><td class="num">${r.rejected}</td><td class="num">${r.awaiting}</td><td class="num">${r.outreach_evolvworks}</td><td class="num">${r.outreach_self}</td><td class="num">${r.response_rate}%</td><td class="num">${r.avg_response_hours == null ? "—" : r.avg_response_hours + " h"}</td></tr>`).join("")}</table>` : '<p class="muted">Nothing shared yet.</p>'}</div>
    <div class="card tablewrap"><h2>${t.rm_view ? "My opportunities" : "Pipeline (internal view)"}</h2>${items.length ? `<table><tr><th>Company · prospect</th><th class="num">Score</th><th>Status</th><th>RM</th><th>RM decision</th><th>Outreach</th><th>Journey</th></tr>
      ${items.map((i) => `<tr><td><a href="#/account/${i.account_id}"><b>${esc(i.account_name)}</b></a><div class="small muted">${esc(i.contact || "")}${i.contact_title ? ", " + esc(i.contact_title) : ""}</div><div class="small faint">${esc((i.headline || "").slice(0, 90))}</div></td>
        <td class="num">${tierPill(i.tier)}<div><b>${i.score ?? "—"}</b></div>${(i.score_reasons || []).length ? `<details class="small"><summary>why</summary>${i.score_reasons.map((x) => `<div class="faint" style="text-align:left">${esc(x)}</div>`).join("")}</details>` : ""}</td>
        <td>${i.status === "withheld" ? P("", "Not pushed") : briefPill(i.status)}${i.links_broken ? `<div class="small" style="color:var(--bad)">${i.links_broken} broken link(s)</div>` : ""}</td>
        <td class="small">${esc(i.rm_name || i.rm_email || "—")}</td>
        <td class="small">${i.response ? `${esc(i.response.confirmation_label || i.response.reason_label || "")}${i.response.park_until ? "until " + fmtDate(i.response.park_until) : ""}${i.response.note ? `<div class="faint">“${esc(i.response.note)}”</div>` : ""}<div class="faint">${ago(i.response.at)} via ${esc(i.response.via)}</div>` : "—"}</td>
        <td>${outPill(i.outreach)}</td>
        <td class="small"><details><summary>${(i.history || []).length} events</summary>${(i.history || []).map((h) => `<div>${new Date(h.at * 1000).toLocaleString()} · <b>${esc(h.event)}</b> · ${esc(h.by)}${h.note ? " · " + esc(h.note) : ""}</div>`).join("")}</details></td></tr>`).join("")}</table>` : '<p class="muted">Nothing here yet.</p>'}</div>`;
};
AFTER.tracker = () => { const v = document.getElementById("ft_v"); if (v) v.onchange = (e) => { S.filters.tracker.view = e.target.value; render(); }; document.getElementById("ft_s").onchange = (e) => { S.filters.tracker.st = e.target.value; render(); }; };

// ---------- AIGTM dashboard: the Kotak framework sheet (same tabs and order), plus recorded work
const FW_GATES = {
  kotak_written_policy: "Written Kotak policy (Tab 2)", kotak_paid_source: "Paid source approval (Tab 3)",
  kotak_target_list: "Target list approval (Tab 4)", kotak_exec_list: "Executive list approval (Tab 5)",
  kotak_activation: "Activation (Tabs 3 and 6)",
};
const fwTable = (cols, rows, empty) => rows.length
  ? `<table><tr>${cols.map((c) => `<th>${c}</th>`).join("")}</tr>${rows.join("")}</table>`
  : `<p class="muted">${empty}</p>`;
const fwList = (items) => items.map((x) => `<div>${esc(x)}</div>`).join("");

// Live counts for each Tab 1 point, from records already stored in the app
const tab1Live = (funds, allSigs) => {
  const sigs = allSigs.filter((x) => x.kind_label === "Form D fund offering notice");
  const regs = allSigs.filter((x) => x.kind_label === "Central Bank of Ireland register snapshot");
  const india = funds.filter((f) => /india/i.test(f.jurisdiction || ""));
  const verified = funds.filter((f) => f.verification_status === "verified").length;
  const prio = funds.filter((f) => f.priority).length;
  const rm = funds.filter((f) => f.rm_owner).length;
  const custody = funds.filter((f) => f.pipeline === "india_custody").length;
  return {
    "1.1": `${sigs.length} fund notice${sigs.length === 1 ? "" : "s"} from SEC EDGAR, all unverified until checked`,
    "1.2": `${india.length} Indian fund record${india.length === 1 ? "" : "s"}; ${custody} in the custody pipeline`,
    "1.5": `${verified} of ${funds.length} fund record${funds.length === 1 ? "" : "s"} verified`,
    "1.6": `${prio} fund${prio === 1 ? "" : "s"} with a priority set`,
    "1.7": `${rm} fund${rm === 1 ? "" : "s"} with a named RM owner`,
    "1.3": `${regs.length} Central Bank of Ireland register snapshot${regs.length === 1 ? "" : "s"} stored`,
    "1.9": `${funds.length} funds, ${sigs.length} SEC notices, ${regs.length} register snapshots stored`,
  };
};

// Tab 1: one panel per workstream point, with its signals, sources and research (data in static/tab1_sources.json)
const tab1SourcesHtml = (d, live) => {
  const src = (x) => `<div class="small"><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.name)}</a>
    <span class="faint">${x.checked ? "· checked on the site" : "· from a search summary, check before use"}</span></div>`;
  const signal = (x) => `<div class="card" style="margin:6px 0;padding:10px 12px">
    <div class="small faint">${esc(x.date || "")} · ${esc(x.source || "")}</div>
    <div><b>${esc(x.title)}</b></div>
    ${x.detail ? `<div class="small">${esc(x.detail)}</div>` : ""}
    ${x.url ? `<div class="small"><a href="${esc(x.url)}" target="_blank" rel="noopener">Open source</a></div>` : ""}</div>`;
  const panels = d.points.map((p) => `<div class="card" style="margin-bottom:12px">
    <div class="row"><span class="faint">Point ${esc(p.point)}</span></div>
    <h3 style="margin:4px 0 8px">${esc(p.heading)}</h3>
    <div class="small" style="margin:6px 0 10px"><b>Live:</b> ${esc((live && live[p.point]) || "Nothing stored yet")}</div>
    <div class="grid g2">
      <div>
        <div class="small faint" style="margin-bottom:4px">Watching for</div>
        <div class="small">${fwList(p.signals)}</div>
        <div class="small faint" style="margin:12px 0 4px">Sources</div>
        ${p.sources.length ? p.sources.map(src).join("") : `<div class="small faint">No source assigned yet</div>`}
      </div>
      <div>
        <div class="small faint" style="margin-bottom:4px">Signals</div>
        ${p.signals_found && p.signals_found.length ? p.signals_found.map(signal).join("") : `<div class="small faint">No signals logged yet.</div>`}
      </div>
    </div>
    ${p.note ? `<div class="small" style="margin-top:10px"><b>Research so far.</b> ${esc(p.note)}</div>` : ""}
  </div>`).join("");
  return `<h2 style="margin:22px 0 8px">Research and signals by point</h2>
    <p class="small muted">${esc(d.intro)}</p>${panels}
    <div class="card"><h3 style="margin:0 0 6px">Not checked yet</h3><div class="small">${fwList(d.not_checked)}</div></div>`;
};

PAGES.framework = async () => {
  const [flow, funds, execs, deals, emerg, appr, sig] = await Promise.all([
    api("/static/framework_flow.json"),
    api("/api/framework/records/fw_fund?limit=200"),
    api("/api/framework/records/fw_exec?limit=200"),
    api("/api/framework/records/fw_deal?limit=200"),
    api("/api/framework/records/fw_emerging?limit=200"),
    api("/api/framework/records/fw_approval?limit=200"),
    api("/api/framework/records/fw_signal?limit=200"),
  ]);
  const num = Number(S.arg);
  const one = num >= 1 && num <= flow.tabs.length ? flow.tabs[num - 1] : null;

  const summary = `<div class="card tablewrap" style="margin-bottom:12px"><h2>Executive summary</h2>
    <table><tr><th>Tab</th><th>Intelligence module</th><th>Aim / business objective</th><th>Outcome: how we achieve it</th><th>Measured by</th><th>Detailed comments / key dependencies</th></tr>
    ${flow.executive_summary.map((r) => `<tr><td>${esc(r.tab)}</td><td><b>${esc(r.module)}</b></td><td class="small">${esc(r.aim)}</td><td class="small">${esc(r.outcome)}</td><td class="small">${esc(r.measured_by)}</td><td class="small" style="white-space:pre-line">${esc(r.comments)}</td></tr>`).join("")}</table></div>`;

  const tabHtml = (t) => `<div class="card" style="margin-bottom:12px">
    <h2>Tab ${esc(t.number)} · ${esc(t.name)}</h2>
    <p class="small"><b>Aim.</b> ${esc(t.aim)}</p>
    <p class="small"><b>Outcome.</b> ${esc(t.outcome)}</p>
    <h3 style="margin:14px 0 6px">Detailed implementation workstreams</h3>
    <div class="tablewrap"><table><tr><th>Point</th><th>Workstream / heading</th><th>Description / activities</th><th>Expected output</th></tr>
      ${t.workstreams.map((w) => `<tr><td>${esc(w.point)}</td><td><b>${esc(w.heading)}</b></td><td class="small">${fwList(w.activities)}</td><td class="small">${esc(w.output)}</td></tr>`).join("")}</table></div>
    <h3 style="margin:14px 0 6px">Platform and source links</h3>
    <div class="tablewrap"><table><tr><th>Platform / source</th><th>Direct URL</th><th>Purpose / use</th></tr>
      ${t.sources.map((x) => `<tr><td><b>${esc(x.name)}</b></td><td class="small"><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.url)}</a></td><td class="small">${esc(x.purpose)}</td></tr>`).join("")}</table></div>
    ${t.actions.length ? `<h3 style="margin:14px 0 6px">Actions, approvals and implementation notes</h3><div class="small">${t.actions.map((a) => `<p style="white-space:pre-line">${esc(a)}</p>`).join("")}</div>` : ""}
    <h3 style="margin:14px 0 6px">Screenshot and evidence tracking</h3>
    <p class="small">${esc(flow.evidence_requirement)}</p>
    <div class="small">${t.evidence.map((e, i) => `<div>SS-${esc(t.number)}-${String(i + 1).padStart(2, "0")} · ${esc(e)}</div>`).join("")}</div>
  </div>`;

  const approvals = fwTable(["Gate", "Evidence", "Note", "Recorded by"], appr.items.map((a) =>
    `<tr><td>${esc(FW_GATES[a.gate] || a.gate)}</td><td>${esc(a.evidence)}</td><td class="small">${esc(a.note || "")}</td><td class="small">${esc(a.recorded_by || "")}</td></tr>`),
    "No Kotak approvals recorded yet.");
  const fundRows = funds.items.slice(0, 15).map((f) => `<tr><td><b>${esc(f.name)}</b><div class="small faint">${esc(f.jurisdiction || "")}</div></td>
    <td class="small">${esc(f.pipeline || "—")}</td><td class="small">${esc(f.priority || "—")}</td><td class="small">${esc(f.india_exposure || "Unknown")}</td>
    <td>${f.verification_status === "verified" ? P("ok", "Verified") : P("", "Unverified")}</td><td class="small">${esc(f.rm_owner || "—")}</td></tr>`);
  const execRows = execs.items.slice(0, 15).map((e) => `<tr><td><b>${esc(e.name)}</b><div class="small faint">${esc(e.fund || "")}</div></td>
    <td class="small">${esc(e.movement_type || "")}</td><td class="small">${esc(e.previous_designation || "—")} → ${esc(e.new_designation || "—")}</td>
    <td class="small">${esc(e.announcement_date || e.effective_date || "")}</td><td class="small">${esc(e.rm_owner || "—")}</td></tr>`);
  const dealRows = deals.items.slice(0, 15).map((d) => `<tr><td><b>${esc(d.security)}</b><div class="small faint">${esc(d.exchange || "")} · ${esc(d.deal_type || "")}</div></td>
    <td class="small">${esc(d.buyer || "—")} / ${esc(d.seller || "—")}</td><td class="small">${esc(d.transaction_date || "")}</td>
    <td class="small">${esc(d.rm_owner || "—")}</td><td class="small"><a href="${esc(d.disclosure_url)}" target="_blank" rel="noopener">Disclosure</a></td></tr>`);
  const emergRows = emerg.items.slice(0, 15).map((e) => `<tr><td><b>${esc(e.name)}</b></td><td>${e.status === "Launched" ? P("ok", "Launched") : P("warn", "Emerging")}</td>
    <td class="small">${esc(e.jurisdiction || "")}</td><td class="small">${esc(e.rm_owner || "—")}</td></tr>`);
  const cbiRows = sig.items.filter((x) => x.kind_label === "Central Bank of Ireland register snapshot").slice(0, 20).map((x) => `<tr><td><b>${esc(x.name)}</b></td>
    <td class="small">As at ${esc(x.as_at || "not stated")}</td><td class="small">${esc(String(x.file_bytes || 0))} bytes, checked ${esc(x.fetched_on || "")}</td>
    <td class="small"><a href="${esc(x.source_url)}" target="_blank" rel="noopener">Central Bank downloads</a></td></tr>`);
  const cbiCard = `<div class="card tablewrap" style="margin-bottom:12px"><h2>Central Bank of Ireland fund registers</h2>
    <p class="small muted">Dated snapshots of the fund registers. Names inside each register are not read yet, so no fund records are created from them.</p>
    <div class="row" style="gap:8px;align-items:center"><button class="btn primary" id="fw_cbi_sync">Check Central Bank registers now</button><span class="small faint" id="fw_cbi_msg"></span></div>
    ${fwTable(["Register", "Date stated", "File", "Source"], cbiRows, "No snapshots stored yet. Press the button to check.")}</div>`;
  const fundsCard = `<div class="card tablewrap" style="margin-bottom:12px"><h2>Funds recorded</h2>${fwTable(["Fund", "Pipeline", "Priority", "India exposure", "Verification", "RM owner"], fundRows, "No funds recorded yet.")}</div>`;
  const execCard = `<div class="card tablewrap" style="margin-bottom:12px"><h2>Senior movements recorded</h2>${fwTable(["Executive", "Movement", "Designation", "Date", "RM owner"], execRows, "No movement alerts recorded yet.")}</div>`;
  const dealCard = `<div class="card tablewrap" style="margin-bottom:12px"><h2>Bulk and block deal signals recorded</h2>${fwTable(["Security", "Buyer / seller", "Date", "RM owner", "Source"], dealRows, "No deal signals recorded yet.")}</div>`;
  const emergCard = `<div class="card tablewrap" style="margin-bottom:12px"><h2>Emerging India funds recorded</h2>${fwTable(["Fund", "Status", "Jurisdiction", "RM owner"], emergRows, "No emerging funds recorded yet.")}</div>`;
  const form = can("approve") ? `<div class="card" style="margin-bottom:12px"><h2>Record a Kotak approval</h2>
    <p class="small muted">Record only after Kotak has approved in writing. Enter the written reference (email or letter ID).</p>
    <div class="row" style="gap:8px;flex-wrap:wrap">
      <select id="fw_gate" style="width:auto">${Object.entries(FW_GATES).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select>
      <input id="fw_ev" placeholder="Written approval reference" style="width:260px">
      <input id="fw_note" placeholder="Note (optional)" style="width:200px">
      <button class="btn primary" id="fw_add">Record approval</button></div></div>` : "";
  const secRows = sig.items.filter((x) => x.kind_label === "Form D fund offering notice").slice(0, 40).map((x) => `<tr><td><b>${esc(x.name)}</b><div class="small faint">CIK ${esc(x.cik || "")}</div></td>
    <td class="small">${esc(x.filed_on || "")}</td><td>${P("", "Unverified")}</td>
    <td class="small"><a href="${esc(x.source_url)}" target="_blank" rel="noopener">SEC filing</a></td></tr>`);
  const secCard = `<div class="card tablewrap" style="margin-bottom:12px"><h2>New fund notices from SEC EDGAR (Form D)</h2>
    <p class="small muted">Notices are unverified until checked against the filing. The check reads the SEC feed when you press the button.</p>
    <div class="row" style="gap:8px;align-items:center"><button class="btn primary" id="fw_sec_sync">Check SEC feed now</button><span class="small faint" id="fw_sec_msg"></span></div>
    ${fwTable(["Fund", "Filed", "Verification", "Source"], secRows, "No notices stored yet. Press the button to check the feed.")}</div>`;
  const approvalsCard = `<div class="card tablewrap" style="margin-bottom:12px"><h2>Kotak approvals recorded</h2>${approvals}</div>`;

  if (!one) {
    return head("AIGTM dashboard", flow.subtitle, "") + summary;
  }
  const sourcesHtml = one.number === 1 ? tab1SourcesHtml(await api("/static/tab1_sources.json"), tab1Live(funds.items, sig.items)) : "";
  // Records shown with each module: Tab 1 and Tab 4 funds, Tab 3 emerging funds, Tab 5 movements, Tab 6 deals.
  const records = {
    1: [secCard, cbiCard, fundsCard], 2: [], 3: [emergCard], 4: [fundsCard], 5: [execCard], 6: [dealCard],
  }[one.number] || [];
  return head("AIGTM dashboard", one.name, "") + tabHtml(one) + sourcesHtml +
    `<h2 style="margin:18px 0 8px">Recorded work</h2>` + form + records.join("") + approvalsCard;
};
AFTER.framework = () => {
  const cbi = document.getElementById("fw_cbi_sync");
  if (cbi) cbi.onclick = () => guard(async () => {
    const r = await post("/api/framework/sync/cbi", {});
    toast(`Central Bank: ${r.registers} registers read, ${r.new} new snapshots`);
    render();
  });
  const sync = document.getElementById("fw_sec_sync");
  if (sync) sync.onclick = () => guard(async () => {
    const r = await post("/api/framework/sync/sec", {});
    toast(`SEC feed read: ${r.read} notices, ${r.new} new`);
    render();
  });
  const b = document.getElementById("fw_add");
  if (!b) return;
  b.onclick = () => guard(async () => {
    const evidence = document.getElementById("fw_ev").value.trim();
    if (!evidence) throw new Error("Enter the written approval reference");
    await post("/api/framework/approvals", { gate: document.getElementById("fw_gate").value, evidence,
      note: document.getElementById("fw_note").value.trim() });
    toast("Approval recorded");
    render();
  });
};

// ---------- Module 12: governance
PAGES.governance = async () => {
  await loadConfig();
  const g = await api("/api/governance");
  const tab = S.arg || "members";
  const gov = S.draft.governance, integ = S.draft.integrations || (S.draft.integrations = { webhooks: [], tech_stack: [] });
  if (!integ.webhooks) integ.webhooks = [];
  if (!integ.tech_stack || !integ.tech_stack.length) integ.tech_stack = defaultStack();
  const tabs = [["members", "Users & roles"], ["ai", "AI, usage & sources"], ["compliance", "Approval & compliance"], ["integrations", "Integrations & tech stack"], ["quality", "Data quality"], ["email", "Email sending"], ["rmoptions", "RM options & allocation"], ["privacy", "Privacy & data rights"], ["audit", "Audit log"], ["security", "Security & confidentiality"]];
  let body = "";
  if (tab === "members") {
    body = `<div class="card"><h2>Members of this workspace</h2><table><tr><th>User</th><th>Role</th><th></th></tr>${g.members.map((m) => `<tr><td><b>${esc(m.name)}</b><div class="small muted">${esc(m.email)}</div></td><td>${P("acc", m.role)}</td><td>${can("members") ? `<button class="btn sm" data-act="renamemember" data-id="${m.id}" data-n="${esc(m.name)}">Rename</button>` : ""}${can("members") && m.id !== S.me.user.id ? `<button class="btn sm" data-act="setpw" data-id="${m.id}" data-n="${esc(m.name || m.email)}">Set password</button>` : ""}${can("members") && m.id !== S.me.user.id ? `<button class="btn sm bad" data-act="rmmember" data-id="${m.id}">Remove</button>` : ""}</td></tr>`).join("")}</table>
      ${can("members") ? `<button class="btn" data-act="addmember" style="margin-top:10px">+ Add user</button>` : ""}</div>
      <div class="card"><h2>Role permissions</h2><table>${Object.entries(g.roles).map(([r, ps]) => `<tr><td><b>${r}</b></td><td class="small">${ps.join(", ")}</td></tr>`).join("")}</table>
      <p class="small muted">Workspaces are fully isolated: every query is scoped to the active client, and a user only sees workspaces they belong to.</p></div>`;
  } else if (tab === "ai") {
    body = `<div class="card"><h2>AI model configuration</h2><div class="grid g2">
      <div class="field"><label>Provider order</label><select data-bind="governance.ai_provider"><option value="auto" ${gov.ai_provider === "auto" ? "selected" : ""}>Auto (Claude first, OpenAI fallback)</option><option value="claude" ${gov.ai_provider === "claude" ? "selected" : ""}>Claude first</option><option value="openai" ${gov.ai_provider === "openai" ? "selected" : ""}>OpenAI first</option></select></div>
      ${inp("governance.monthly_ai_limit", "Monthly AI call limit (0 = no limit)", gov.monthly_ai_limit, "num")}
      ${inp("governance.claude_model", "Claude model (blank = " + g.default_models.claude + ")", gov.claude_model)}${inp("governance.openai_model", "OpenAI model (blank = " + g.default_models.openai + ")", gov.openai_model)}</div>
      <p class="small">Keys on the server: Claude ${g.providers.claude ? P("ok", "configured") : P("bad", "missing")} · OpenAI ${g.providers.openai ? P("ok", "configured") : P("bad", "missing")}. Keys are set as server environment variables, never stored in the database.</p>
      <p class="small muted">This month: ${g.usage.ai_calls || 0} AI calls, ${g.usage.fetches || 0} source fetches.</p></div>
      <div class="card"><h2>Source management</h2>${area("governance.blocked_domains", "Blocked domains (never used as evidence), one per line", lines(gov.blocked_domains), 4, "lines")}
      <p class="small muted">Feeds and search queries are managed per client in Client setup → Signals & research.</p></div>`;
  } else if (tab === "compliance") {
    body = `<div class="card"><h2>Workflow approval</h2>${chk("governance.require_approval", "Require human approval before any message can be marked sent", gov.require_approval)}
      ${inp("governance.retention_days", "Data retention (days) for dismissed signals and activity", gov.retention_days, "num")}
      ${can("configure") ? `<button class="btn" data-act="retention">Run retention clean-up now</button>` : ""}</div>
      <div class="card"><h2>Governance rules (always on)</h2><ol class="small">${g.rules.map((r) => `<li style="margin:4px 0">${esc(r)}</li>`).join("")}</ol></div>`;
  } else if (tab === "integrations") {
    body = `<div class="card"><div class="row between"><h2>Webhooks (CRM, Zapier, Make, Slack)</h2><button class="btn sm" data-act="addrow" data-path="integrations.webhooks" data-tpl='{"url":"","events":["message.approved","handover.ready"]}'>+ Add webhook</button></div>
      <p class="small muted">The platform posts JSON to these HTTPS URLs on events: <span class="mono">message.approved</span>, <span class="mono">handover.ready</span>.</p>
      ${integ.webhooks.map((w, i) => `<div class="grid" style="grid-template-columns:2fr 1fr auto;gap:8px;align-items:end">${inp(`integrations.webhooks.${i}.url`, "HTTPS URL", w.url)}${inp(`integrations.webhooks.${i}.events`, "Events (comma)", (w.events || []).join(", "), "csv")}<div class="field"><button class="btn sm bad" data-act="delrow" data-path="integrations.webhooks" data-i="${i}">×</button></div></div>`).join("") || '<p class="muted small">No webhooks.</p>'}
      <p class="small muted">Server integrations: SerpApi ${g.env_integrations.serpapi ? "configured" : "not set"} · SMTP ${g.env_integrations.smtp ? "configured" : "not set"}. CSV export is available on Accounts, Decision makers and Leads.</p></div>
      <div class="card tablewrap"><div class="row between"><h2>Technology stack</h2><button class="btn sm" data-act="addrow" data-path="integrations.tech_stack" data-tpl='{"layer":"","purpose":"","tool":"","owner":"","monthly_cost":0,"notes":""}'>+ Add layer</button></div>
      <table><tr><th>Layer</th><th>Purpose</th><th>Tool</th><th>Owner</th><th>USD / month</th><th>Notes</th><th></th></tr>${integ.tech_stack.map((r, i) => `<tr>${["layer", "purpose", "tool", "owner", "monthly_cost", "notes"].map((k) => `<td><input data-bind="integrations.tech_stack.${i}.${k}" data-t="${k === "monthly_cost" ? "num" : "text"}" value="${esc(r[k] ?? "")}"></td>`).join("")}<td><button class="btn sm bad" data-act="delrow" data-path="integrations.tech_stack" data-i="${i}">×</button></td></tr>`).join("")}
      <tr><td colspan="4" class="small muted">Total</td><td class="num"><b>${integ.tech_stack.reduce((a, r) => a + Number(r.monthly_cost || 0), 0)}</b></td><td colspan="2"></td></tr></table></div>`;
  } else if (tab === "quality") {
    body = `<div class="card"><h2>Data quality</h2><table>${g.data_quality.map((q) => `<tr><td>${esc(q.check)}</td><td class="num" style="width:120px">${q.ok} / ${q.total}</td><td style="width:200px"><div class="bar"><i style="width:${q.total ? 100 * q.ok / q.total : 0}%;background:${q.total && q.ok / q.total > 0.7 ? "var(--ok)" : "var(--warn)"}"></i></div></td></tr>`).join("")}</table></div>
      <div class="card"><h2>Recent background jobs</h2><table><tr><th>Job</th><th>Status</th><th>Detail</th><th>Started</th></tr>${g.jobs.map((j) => `<tr><td>${esc(j.type)}</td><td>${P(j.status === "done" ? "ok" : j.status === "error" ? "bad" : "warn", j.status)}</td><td class="small">${esc(j.error || j.progress || "")}</td><td class="small">${ago(j.created_at)}</td></tr>`).join("")}</table></div>`;
  } else if (tab === "security") {
    const row = (area, now, next) => `<tr><td><b>${area}</b></td><td class="small">${now}</td><td class="small">${next}</td></tr>`;
    body = `<div class="banner">MVP status. These are planning items to agree with the client before scaling beyond the MVP; nothing below claims a certification or a final security architecture.</div>
      <div class="card tablewrap"><h2>Security & confidentiality plan</h2><table><tr><th>Area</th><th>In place in the MVP</th><th>To decide before scaling</th></tr>
      ${row("Data residency", "Google Cloud: app and database in Mumbai (asia-south1), global load balancer and CDN at the edge", "Confirm the client's residency and outsourcing requirements (MAS TRM / outsourcing guidelines, bank policy)")}
      ${row("Access control", "Per-workspace isolation; roles (owner, admin, analyst, sales/RM, viewer); RMs see only their own opportunities", "SSO with the bank's identity provider; MFA; periodic access reviews")}
      ${row("Encryption", "HTTPS in transit; secure, HTTP-only session cookies", "Encryption at rest for the database and backups; key management")}
      ${row("Personal data", "Business contacts only, with source links; no personal social media scraping; PDPA note on each contact", "PDPA/DPDP data-processing agreement; retention and deletion schedule; data-subject requests")}
      ${row("Bank information", "No bank customer data is stored; intelligence is from public sources", "Rules for what RMs may enter (notes, replies); DLP review of email content")}
      ${row("Email", "Response links open a confirmation page (scanner-safe); tokens per opportunity", "SPF/DKIM/DMARC on the sending domain; link expiry")}
      ${row("Audit", "Every approval, release, RM response and export is logged", "Log retention period; export to the bank's SIEM")}
      ${row("AI providers", "API keys held in server environment only; monthly AI call limit", "Provider data-retention terms; which data may be sent to AI models")}
      </table></div>`;
  } else if (tab === "email") {
    const e = await api("/api/email/settings");
    S.cache.emailPresets = e.presets;
    const pr = e.presets, cur = e.provider || "gmail";
    body = `<div class="card"><div class="row between"><h2 style="margin:0">Email sending</h2>${e.configured ? P("ok", e.source === "server" ? "Configured on the server" : "Configured for this workspace") : P("warn", "Not set up")}</div>
      <p class="small muted">Used for RM intelligence emails and handover emails with Accept / Hold / Reject buttons. Until this is set up, the buttons stay disabled and RMs use the in-app RM inbox.</p>
      ${e.source === "server" ? `<div class="banner info">Sending is configured with server environment variables (from ${esc(e.server_from)}). Those take priority over the settings below.</div>` : ""}
      ${e.last_test ? `<div class="banner ${e.last_test.ok ? "info" : ""}">Last test to ${esc(e.last_test.to)}: ${e.last_test.ok ? "sent ✓" : "failed: " + esc(e.last_test.error)}</div>` : ""}
      ${can("configure") ? `<form id="emf" class="stack" style="margin-top:10px" autocomplete="off">
        <div class="grid g2"><div class="field"><label>Provider</label><select name="provider" id="em_prov">${Object.entries(pr).map(([k, v]) => `<option value="${k}" ${cur === k ? "selected" : ""}>${esc(v.label)}</option>`).join("")}</select></div>
          <div class="field"><label>SMTP server</label><input name="host" id="em_host" value="${esc(e.host || pr[cur].host)}" placeholder="smtp.example.com"></div>
          <div class="field"><label>Port</label><input name="port" id="em_port" value="${esc(e.port || pr[cur].port)}"></div>
          <div class="field"><label>Username</label><input name="user" id="em_user" value="${esc(e.user || pr[cur].user || "")}" placeholder="usually your email address" autocomplete="off"></div>
          <div class="field"><label>Password / app password</label><input type="password" name="password" autocomplete="new-password" placeholder="${e.has_password ? "saved (leave blank to keep)" : "app password or API key"}"></div>
          <div class="field"><label>Send from (email address)</label><input name="from" value="${esc(e.from)}" placeholder="you@yourcompany.com"></div>
          <div class="field"><label>Sender name</label><input name="from_name" value="${esc(e.from_name)}"></div>
          <div class="field"><label>Encryption</label><select name="starttls"><option value="1" ${e.starttls !== false ? "selected" : ""}>STARTTLS (port 587)</option><option value="0" ${e.starttls === false ? "selected" : ""}>None / SSL on port 465</option></select></div></div>
        <div class="row"><button class="btn primary">Save</button>${e.configured && e.source !== "server" ? `<button type="button" class="btn" data-act="testemail">Send test email</button><button type="button" class="btn bad" data-act="clearemail">Remove</button>` : ""}</div></form>` : '<p class="small">Only admins can change email settings.</p>'}</div>
      <div class="card"><h2>Quickest setup: Gmail or Google Workspace</h2><ol class="small">
        <li>Turn on 2-Step Verification for the Google account you want to send from.</li>
        <li>Open <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener">myaccount.google.com/apppasswords</a>, create an app password named “AIGTM” and copy the 16 characters.</li>
        <li>Here: Provider Gmail, Username and Send from = that Gmail address, Password = the app password. Save, then Send test email.</li></ol>
        <p class="small muted">Microsoft 365 works the same way with an app password, if your admin allows SMTP sending. For a branded sending domain later, use SendGrid or Brevo with SPF/DKIM set up on the domain.</p>
        <p class="small faint">The password is stored with this workspace's settings and is never sent back to the browser. For production, the server environment variables (SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, MAIL_FROM) are preferred.</p></div>`;
  } else if (tab === "rmoptions") {
    const d = await api("/api/delivery/settings"), st = d.settings;
    const rows = (key, cur, def) => Object.keys(def).map((k) => `<tr><td class="small mono">${esc(k)}</td><td class="small faint">${esc(def[k])}</td><td><input data-lbl="${key}" data-k="${k}" value="${esc(cur[k])}" ${can("configure") ? "" : "disabled"}></td></tr>`).join("");
    body = `<div class="card"><h2>What the RM sees when accepting</h2><p class="small muted">Wording of the one-click options in the RM inbox and on the email response page. Change it here once it is agreed with the client; reports keep working because the underlying options stay the same.</p>
      <h3 style="margin:10px 0 4px;font-size:14px">“What have you done?”</h3><table><tr><th>Option</th><th>Default wording</th><th>Wording shown to RMs</th></tr>${rows("confirmations", st.confirmations, d.defaults.confirmations)}</table>
      <h3 style="margin:14px 0 4px;font-size:14px">“Who does the outreach?”</h3><table><tr><th>Option</th><th>Default wording</th><th>Wording shown to RMs</th></tr>${rows("outreach_modes", st.outreach_modes, d.defaults.outreach_modes)}</table></div>
      <div class="card"><h2>Allocation and email</h2><div class="grid g3">
        <div class="field"><label>RM allocation</label><select id="ro_mode" ${can("configure") ? "" : "disabled"}>${Object.entries(d.allocation_modes).map(([k, l]) => `<option value="${k}" ${st.allocation_mode === k ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></div>
        <div class="field"><label>Weekly meeting day</label><select id="ro_day" ${can("configure") ? "" : "disabled"}>${d.weekdays.map((w) => `<option ${st.allocation_day === w ? "selected" : ""}>${w}</option>`).join("")}</select></div>
        <div class="field"><label>RM email design</label><select id="ro_style" ${can("configure") ? "" : "disabled"}><option value="rich" ${st.email_style === "rich" ? "selected" : ""}>Rich</option><option value="simple" ${st.email_style === "simple" ? "selected" : ""}>Simple</option></select></div></div>
        ${can("configure") ? `<button class="btn primary" data-act="saverm">Save</button> <button class="btn" data-act="resetrm">Reset wording to defaults</button>` : ""}</div>`;
  } else if (tab === "privacy") {
    const pv = await api("/api/privacy");
    const fmt = (t) => t ? new Date(t * 1000).toLocaleDateString() : "—";
    const open = pv.dsrs.filter((d) => d.status === "open");
    body = `<div class="banner info">Policies (version ${esc(pv.policy_version)}): ${Object.entries({ privacy: "Privacy", terms: "Terms", cookies: "Cookies", dpa: "DPA", retention: "Retention", breach: "Breach response", subprocessors: "Sub-processors", transfers: "Transfers" }).map(([k, l]) => `<a href="/legal/${k}" target="_blank" rel="noopener">${l}</a>`).join(" · ")}. Drafts pending legal review.</div>
      <div class="card"><div class="row between"><h2 style="margin:0">Data subject requests ${open.length ? P(open.some((d) => d.overdue) ? "bad" : "warn", open.length + " open") : P("ok", "none open")}</h2>${can("configure") ? `<button class="btn sm primary" data-act="newdsr">+ Log a request</button>` : ""}</div>
        <p class="small muted">Deadlines: UK one month · Singapore 30 days · California 45 days. Record every request, including ones received by email.</p>
        ${pv.dsrs.length ? `<table><tr><th>From</th><th>Type</th><th>Jurisdiction</th><th>Received</th><th>Due</th><th>Status</th><th></th></tr>${pv.dsrs.map((d) => `<tr><td><b>${esc(d.subject)}</b><div class="small faint">${esc(d.subject_kind === "platform_user" ? "platform user" : "business contact")}${d.note ? " · " + esc(d.note) : ""}</div></td>
          <td class="small">${esc(pv.types[d.type] || d.type)}</td><td class="small">${esc(d.jurisdiction)}</td><td class="small">${fmt(d.received_at)}</td>
          <td class="small">${fmt(d.due_at)}${d.status === "open" ? `<div style="color:var(--${d.overdue ? "bad" : d.days_left < 7 ? "warn" : "muted"})">${d.overdue ? "OVERDUE" : d.days_left + " days left"}</div>` : ""}</td>
          <td>${d.status === "open" ? P("warn", "Open") : P("ok", "Closed")}${d.outcome ? `<div class="small faint">${esc(d.outcome)}</div>` : ""}</td>
          <td>${d.status === "open" && can("configure") ? `<button class="btn sm" data-act="closedsr" data-id="${d.id}">Close</button>` : ""}</td></tr>`).join("")}</table>` : '<p class="muted small">No requests yet.</p>'}</div>
      <div class="card"><h2>Find a person's data</h2><p class="small muted">Search business contacts by name, email or LinkedIn URL, then export (access request), stop contact (objection) or erase. Erased and opted-out people go on the suppression list so they are never re-added.</p>
        <div class="row"><input id="pv_q" placeholder="Name, email or LinkedIn URL" style="max-width:360px"><button class="btn" data-act="pvsearch">Search</button></div><div id="pv_res" style="margin-top:10px"></div></div>
      <div class="grid g2"><div class="card"><h2>Retention</h2><div class="grid g2">
        ${inp("governance.contact_retention_days", "Delete inactive business contacts after (days)", pv.retention.contact_days, "num")}
        ${inp("governance.retention_days", "Delete dismissed signals after (days)", pv.retention.signals_days, "num")}
        ${inp("governance.email_log_retention_days", "Delete email copies after (days)", pv.retention.email_log_days, "num")}
        ${inp("governance.audit_retention_days", "Keep audit log for (days)", pv.retention.audit_days, "num")}</div>
        <p class="small muted">Runs automatically every day. Minimum 30 days.</p>${can("configure") ? `<div class="row"><button class="btn sm primary" data-act="savegov">Save</button><button class="btn sm" data-act="runretention">Run now</button></div>` : ""}</div>
      <div class="card"><h2>Backups</h2><p class="small">${pv.backups.type === "sqlite" ? `Daily database copies on the server's persistent disk, last 14 kept. Latest: <b>${esc(pv.backups.latest || "none yet")}</b> (${pv.backups.files.length} on disk).` : "Managed by the database provider."}</p>
        <p class="small muted">Off-site copies (a second region or storage bucket) are recommended before production; see the compliance plan.</p>${can("configure") ? `<button class="btn sm" data-act="runbackup">Back up now</button>` : ""}</div></div>
      <div class="grid g2"><div class="card"><h2>Policy acceptance</h2><table>${pv.acceptance.map((a) => `<tr><td><b>${esc(a.name || "")}</b><div class="small faint">${esc(a.email)}</div></td><td class="small">${a.at ? "Accepted " + fmt(a.at) : P("warn", "Not yet")}</td></tr>`).join("")}</table><p class="small faint">Email-only RMs accept when they first sign in.</p></div>
      <div class="card"><h2>Suppression list (${pv.suppressions.length})</h2>${pv.suppressions.length ? `<table>${pv.suppressions.slice(0, 50).map((x) => `<tr><td><b>${esc(x.name)}</b><div class="small faint">${esc(x.organisation || "")}</div></td><td class="small">${esc(x.reason || "")}<div class="faint">${fmt(x.created_at)} · ${esc(x.by || "")}</div></td></tr>`).join("")}</table>` : '<p class="muted small">Nobody has opted out.</p>'}</div></div>`;
  } else if (tab === "audit") {
    const a = await api("/api/audit?limit=300");
    body = `<div class="card tablewrap"><h2>Audit log</h2><table><tr><th>When</th><th>Who</th><th>Action</th><th>Record</th><th>Detail</th></tr>${a.items.map((x) => `<tr><td class="small">${new Date(x.at * 1000).toLocaleString()}</td><td class="small">${esc(x.user_email)}</td><td>${P("line", x.action)}</td><td class="small mono">${esc(x.kind || "")} ${esc(x.record_id || "")}</td><td class="small mono" style="max-width:380px;overflow-wrap:anywhere">${esc(x.detail || "")}</td></tr>`).join("")}</table></div>`;
  }
  const saveable = ["ai", "compliance", "integrations"].includes(tab) && can("configure");
  return head("Governance & technology stack", "Permissions, AI configuration, sources, approvals, integrations, audit and data quality.", saveable ? `<button class="btn primary" data-act="savegov">Save</button>` : "") +
    `<div class="tabs">${tabs.map(([k, l]) => `<a href="#/governance/${k}" class="${tab === k ? "on" : ""}">${l}</a>`).join("")}</div>` + body;
};
function defaultStack() {
  return [["Public signals", "Find dated business signals", "News search, RSS feeds, regulator registers"], ["Contact data", "Find and verify decision makers", "LinkedIn Sales Navigator, Apollo, ZoomInfo"],
    ["Enrichment", "Fill in account and contact data", "Clay"], ["Email outreach", "Sequences with approval", "Smartlead"], ["LinkedIn outreach", "Sequences with approval", "HeyReach"],
    ["AI reasoning", "Research, scoring, drafts, briefs", "Claude, OpenAI"], ["Alerts", "Notify the sales owner", "Gmail or Outlook, webhooks"], ["CRM", "Hold leads and handovers", "Client's own CRM"]]
    .map(([layer, purpose, tool]) => ({ layer, purpose, tool, owner: "", monthly_cost: 0, notes: "" }));
}

// ---------- Module 13: planner
PAGES.planner = async () => {
  const plans = await records("plan");
  const p = plans[0];
  S.cache.plan = p;
  return head("30-60-90-day GTM plan", "AI-generated from the client's objectives and the live pipeline. Edit statuses as you go.",
    can("write") ? `<button class="btn primary" data-act="genplan">${p ? "Regenerate plan" : "Generate plan"}</button>` : "") +
    (p ? `<div class="grid g3">${p.phases.map((ph, pi) => `<div class="card"><h2>${esc(ph.window)}</h2>${ph.goal ? `<p class="small muted">${esc(ph.goal)}</p>` : ""}
      ${(ph.items || []).map((it, ii) => `<div style="padding:8px 0;border-bottom:1px solid var(--line)"><div class="row between"><b class="small">${esc(it.activity)}</b>
        <select style="width:auto;font-size:12px;padding:2px 6px" data-act-change="planstatus" data-p="${pi}" data-i="${ii}">${["Not started", "In progress", "Done", "Blocked"].map((s) => `<option ${it.status === s ? "selected" : ""}>${s}</option>`).join("")}</select></div>
        <div class="small faint">${esc(it.owner || "")}${it.done_when ? " · done when: " + esc(it.done_when) : ""}${it.module ? " · " + esc(it.module) : ""}</div></div>`).join("")}</div>`).join("")}</div>
      ${(p.kpis || []).length ? `<div class="card" style="margin-top:12px"><h2>KPIs</h2><div class="grid g4">${p.kpis.map((k) => `<div><div class="small muted">${esc(k.name)}</div><b>${esc(k.target)}</b></div>`).join("")}</div></div>` : ""}
      <p class="small faint" style="margin-top:8px">Generated by ${esc(p.generated_by)} · ${ago(p.generated_at)}</p>`
      : emptyCard("No plan yet", "Generate a roadmap tailored to this client's objectives and current pipeline."));
};

// ------------------------------------------------------------ actions
const ACT = {
  logout: () => guard(async () => { await post("/api/auth/logout"); S.me = null; root.innerHTML = ""; renderAuth(); }),
  menu: () => document.getElementById("side").classList.toggle("open"),
  theme: () => toggleTheme(),
  scan: () => startJob(post("/api/scan"), "Live scan", (r) => { const f = S.filters.signals || (S.filters.signals = { q: "", type: "", strength: "", conf: "", status: "active" }); f.q = "";
    toast(`Scan complete: ${r.new_signals} new signals, ${r.opportunities} opportunities, ${r.briefs || 0} briefs for approval`); if (location.hash.startsWith("#/signals")) render(); else location.hash = "#/signals"; }),
  clearsigfilters: () => { Object.assign(S.filters.signals, { type: "", strength: "", conf: "", q: "" }); render(); },
  scanscope: (el) => { S.filters.signals.scope = el.dataset.v; render(); },
  customscan: () => { const q = prompt("Search query to scan now (for example: \"company name\" expansion):"); if (q) startJob(post("/api/scan", { query: q }), "Live scan"); },
  assist: (el) => guard(async () => {
    const out = document.getElementById("as_out");
    out.innerHTML = '<div class="row muted"><span class="spin"></span> Reading and structuring…</div>';
    el.disabled = true;
    try {
      const r = await post("/api/setup/assistant", { text: document.getElementById("as_text").value, website: document.getElementById("as_web").value });
      S.proposal = r.proposal; S.proposal.setup_brief = document.getElementById("as_text").value;
      const c = r.proposal;
      out.innerHTML = `<div class="card" style="background:var(--panel-2)"><h3>Proposed configuration ${r.read_website ? P("ok", "website read") : ""}</h3>
        <div class="small"><b>${esc(c.company.name)}</b>: ${esc(c.company.value_prop)}<br>Products: ${c.company.products.map((p) => esc(p.name)).join(", ")}<br>
        Industries: ${esc(c.icp.industries.join(", "))}<br>Regions: ${esc(c.icp.regions.join(", "))}<br>Personas: ${c.personas.map((p) => esc(p.label || p.role)).join(", ")}<br>
        Signal queries: ${c.signals.queries.map(esc).join(" · ")}<br>Channel rules: ${c.channels.regions.map((x) => esc(x.region) + (x.email_allowed ? "" : " (no email)")).join(", ")}</div>
        <details><summary>Full JSON</summary><pre class="mono" style="white-space:pre-wrap">${esc(JSON.stringify(c, null, 2))}</pre></details>
        <button class="btn primary" data-act="applyproposal" style="margin-top:8px">Apply and save</button></div>`;
    } catch (e) { out.innerHTML = `<div class="banner">${esc(e.message)}</div>`; }
    el.disabled = false;
  }),
  applyproposal: () => guard(async () => { await api("/api/config", { method: "PUT", body: { config: S.proposal } }); toast("Configuration saved"); S.me = await api("/api/me"); location.hash = "#/setup/company"; render(); }),
  saveconfig: () => guard(async () => { await api("/api/config", { method: "PUT", body: { config: S.draft } }); toast("Configuration saved"); S.me = await api("/api/me"); render(); }),
  savescoring: () => guard(async () => { await api("/api/config", { method: "PUT", body: { config: { scoring: S.draft.scoring } } }); toast("Saved. All accounts rescored."); render(); }),
  savegov: () => guard(async () => { await api("/api/config", { method: "PUT", body: { config: { governance: S.draft.governance, integrations: S.draft.integrations } } }); toast("Saved"); render(); }),
  addrow: (el) => { const arr = getPath(S.draft, el.dataset.path) || []; arr.push(JSON.parse(el.dataset.tpl)); setPath(S.draft, el.dataset.path, arr); rerenderKeepDraft(); },
  delrow: (el) => { const arr = getPath(S.draft, el.dataset.path); arr.splice(Number(el.dataset.i), 1); rerenderKeepDraft(); },
  verifysig: (el) => guard(async () => { const note = prompt("How did you verify it? (for example: read the source, confirmed with a second source)") || ""; await post(`/api/signals/${el.dataset.id}/verify`, { verified: true, note }); toast("Marked verified"); render(); }),
  conflictsig: (el) => guard(async () => { const note = prompt("What conflicts?") || ""; await post(`/api/signals/${el.dataset.id}/verify`, { verified: false, conflict: true, note }); render(); }),
  fixcompany: (el) => guard(async () => { const v = prompt("Organisation this signal is about:", el.dataset.v === "Unidentified" ? "" : el.dataset.v); if (v) { await patch(`/api/records/signal/${el.dataset.id}`, { company: v }); toast("Linked to account " + v); render(); } }),
  sigopp: (el) => guard(async () => { await post(`/api/signals/${el.dataset.id}/opportunity`); toast("Opportunity ready"); location.hash = "#/opportunities"; }),
  pin: (el) => guard(async () => { await patch(`/api/records/signal/${el.dataset.id}`, { pinned: el.dataset.v === "1" }); render(); }),
  dismiss: (el) => guard(async () => { await patch(`/api/records/signal/${el.dataset.id}`, { status: "dismissed" }); render(); }),
  addsignal: () => modal(`<h2>Add a signal from a source URL</h2><p class="small muted">The page is fetched, so the evidence and link are real.</p>
    <form id="msf" class="stack"><div><label>Source URL</label><input name="url" required placeholder="https://…"></div><div><label>Organisation it is about</label><input name="company"></div>
    <div class="grid g2"><div><label>Signal type</label><select name="type">${["funding", "leadership", "expansion", "hiring", "technology", "product", "mna", "regulatory", "initiative", "vendor_change"].map((t) => `<option>${t}</option>`).join("")}</select></div>
    <div><label>Strength</label><select name="strength"><option>Strong</option><option selected>Medium</option><option>Weak</option></select></div></div>
    <div class="row"><button class="btn primary">Fetch and add</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
    (m) => { m.querySelector("#msf").onsubmit = (e) => { e.preventDefault(); guard(async () => { await post("/api/signals/manual", Object.fromEntries(new FormData(e.target))); closeModal(); toast("Signal added"); render(); }); }; }),
  validateconf: (el) => guard(async () => { await post(`/api/accounts/${el.dataset.id}/confidence/validate`, { validated: true }); toast("Validated"); render(); }),
  newlist: () => guard(async () => { const name = prompt("List or research project name:"); if (name) { await post("/api/lists", { name }); toast("List created"); render(); } }),
  addaccount: () => guard(async () => {
    const lists = await records("list");
    modal(`<h2>Add account</h2><form id="maf" class="stack"><div><label>Company name</label><input name="name" required></div><div><label>Official website</label><input name="website" placeholder="https://"></div>
      <div><label>Industry (optional)</label><input name="industry"></div><div><label>Add to list</label><select name="list_id"><option value="">None</option>${lists.map((l) => `<option value="${l.id}">${esc(l.name)}</option>`).join("")}</select></div>
      <div class="row"><button class="btn primary">Add</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
      (m) => { m.querySelector("#maf").onsubmit = (e) => { e.preventDefault(); guard(async () => { const a = await post("/api/accounts", Object.fromEntries(new FormData(e.target))); closeModal(); location.hash = "#/account/" + a.id; }); }; });
  }),
  editaccount: async () => {
    const a = S.cache.account.account, lists = S.cache.account.lists;
    const mem = (await api("/api/delivery/members")).members;
    modal(`<h2>Edit account</h2><form id="mef" class="stack"><div><label>Name</label><input name="name" value="${esc(a.name)}"></div><div><label>Official website</label><input name="website" value="${esc(a.website)}"></div>
      <div class="grid g2"><div><label>Relationship manager (receives this account's intelligence)</label><select name="rm_user_id"><option value="">Not assigned</option>${mem.map((m) => `<option value="${m.id}" ${a.rm_user_id === m.id ? "selected" : ""}>${esc(m.name || m.email)}</option>`).join("")}</select></div>
        <div><label>Country</label><input name="country" value="${esc(a.country || "")}" placeholder="e.g. Singapore, Ireland, India"></div></div>
      <div><label>Owner</label><input name="owner" value="${esc(a.owner || "")}"></div>
      <div><label>Lists</label>${lists.map((l) => `<label class="row small" style="font-weight:500"><input type="checkbox" style="width:auto" name="list" value="${l.id}" ${(a.lists || []).includes(l.id) ? "checked" : ""}> ${esc(l.name)}</label>`).join("") || '<span class="small faint">No lists yet</span>'}</div>
      <label class="row small" style="font-weight:500"><input type="checkbox" style="width:auto" name="excluded" ${a.excluded ? "checked" : ""}> Exclude from targeting</label>
      <div class="row"><button class="btn primary">Save</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
      (m) => { m.querySelector("#mef").onsubmit = (e) => { e.preventDefault(); const fd = new FormData(e.target);
        guard(async () => { await patch(`/api/records/account/${a.id}`, { name: fd.get("name"), website: fd.get("website"), owner: fd.get("owner"), rm_user_id: fd.get("rm_user_id"), country: fd.get("country"), lists: fd.getAll("list"), excluded: !!fd.get("excluded"), excluded_reason: fd.get("excluded") ? "Excluded by " + S.me.user.email : "" }); closeModal(); render(); }); }; });
  },
  editeco: () => {
    const a = S.cache.account.account;
    modal(`<h2>Account ecosystem</h2><p class="small muted">Who is involved: end company, site, operator, procurement path, incumbent. Mark verified only with a source.</p><form id="meco">${(a.ecosystem || []).map((e, i) => `<div class="grid" style="grid-template-columns:1fr 1fr 1fr 70px;gap:6px;align-items:end">
      <div class="field"><label>${esc(e.role)}</label><input name="v${i}" value="${esc(e.value)}"></div><div class="field"><label>Source URL</label><input name="s${i}" value="${esc(e.source_url)}"></div><div class="field"><label>&nbsp;</label><span class="small faint">${esc(e.role)}</span></div>
      <div class="field"><label>Verified</label><input type="checkbox" style="width:auto" name="c${i}" ${e.verified ? "checked" : ""}></div></div>`).join("")}
      <div class="row"><button class="btn primary">Save</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
      (m) => { m.querySelector("#meco").onsubmit = (ev) => { ev.preventDefault(); const fd = new FormData(ev.target);
        const eco = a.ecosystem.map((e, i) => ({ role: e.role, value: fd.get("v" + i), source_url: fd.get("s" + i), verified: !!fd.get("c" + i) && String(fd.get("s" + i)).startsWith("http") }));
        guard(async () => { await patch(`/api/records/account/${a.id}`, { ecosystem: eco }); closeModal(); render(); }); }; });
  },
  enrich: (el) => startJob(post(`/api/accounts/${el.dataset.id}/enrich`), "Website research"),
  rescore: (el) => guard(async () => { await post(`/api/accounts/${el.dataset.id}/rescore`); toast("Rescored"); render(); }),
  addcontact: (el) => modal(`<h2>Add a decision maker</h2><p class="small muted">A source link is required: company leadership page, licensed database record, press release, or a public professional profile you checked.</p>
    <form id="mcf" class="stack"><div class="grid g2"><div><label>Full name</label><input name="name" required></div><div><label>Designation</label><input name="title"></div>
    <div><label>Department</label><input name="department"></div><div><label>Seniority</label><input name="seniority"></div>
    <div><label>Role in decision</label><select name="role">${["economic_buyer", "decision_owner", "influencer", "approver", "gatekeeper"].map((r) => `<option value="${r}">${roleLabel(r)}</option>`).join("")}</select></div>
    <div><label>Region (for channel rules)</label><input name="region"></div>
    <div><label>Business email (public or licensed)</label><input name="email"></div><div><label>Profile URL</label><input name="profile_url"></div></div>
    <div><label>Source URL</label><input name="source_url" required placeholder="https://"></div><div><label>Lawful basis / consent note</label><input name="lawful_basis"></div>
    <div class="row"><button class="btn primary">Add</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
    (m) => { m.querySelector("#mcf").onsubmit = (e) => { e.preventDefault(); guard(async () => { await post("/api/contacts", Object.assign(Object.fromEntries(new FormData(e.target)), { account_id: el.dataset.id })); closeModal(); render(); }); }; }),
  editprofile: (el) => modal(`<h2>LinkedIn profile link</h2><p class="small muted">Shown under “Who to talk to” on the brief. Paste the full link, for example https://www.linkedin.com/in/name. Leave empty to remove it.</p>
    <form id="pff" class="stack"><div><label>Profile link</label><input name="profile_url" value="${esc(el.dataset.url || "")}" placeholder="https://"></div>
    <div class="row"><button class="btn primary">Save</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
    (m) => { m.querySelector("#pff").onsubmit = (e) => { e.preventDefault(); guard(async () => { await post(`/api/contacts/${el.dataset.id}/profile`, { profile_url: new FormData(e.target).get("profile_url") || "" }); toast("Link saved"); closeModal(); render(); }); }; }),
  verifycontact: (el) => guard(async () => {
    const v = el.dataset.v === "1";
    const note = v ? prompt("How was this person verified? (for example: on the company leadership page, checked 18 Nov)") : "Unverified by " + S.me.user.email;
    if (v && !note) return;
    await post(`/api/contacts/${el.dataset.id}/verify`, { verified: v, note }); render();
  }),
  draftoutreach: (el) => startJob(post("/api/outreach/draft", { contact_id: el.dataset.id }), "Drafting outreach", () => { location.hash = "#/outreach"; }),
  approvestep: (el) => guard(async () => {
    const id = el.dataset.id, n = el.dataset.n, sub = document.getElementById(`sub_${id}_${n}`), body = document.getElementById(`body_${id}_${n}`);
    await post(`/api/outreach/${id}/approve`, { n: Number(n), subject: sub ? sub.value : "", body: body ? body.value : "" }); toast("Approved"); render();
  }),
  emailhandover: (el) => guard(async () => {
    const mem = (await api("/api/delivery/members")).members;
    modal(`<h2>Verify and email to the RM</h2><p class="small muted">A person must check the card before it leaves the system. The RM receives it by email${""} with <b>Accept</b>, <b>Hold</b> and <b>Reject</b> buttons, and their answer updates this lead and the tracker.</p>
      <form id="mhf" class="stack">
      <label class="row small" style="font-weight:500"><input type="checkbox" style="width:auto" required> I opened the sources and they support the buying signals</label>
      <label class="row small" style="font-weight:500"><input type="checkbox" style="width:auto" required> The contacts are verified and their titles are current</label>
      <label class="row small" style="font-weight:500"><input type="checkbox" style="width:auto" required> The recommended approach and questions are accurate</label>
      <div><label>Verification note (recorded in the audit log)</label><textarea name="verification_note" rows="2" required placeholder="e.g. Checked IIFL Finance articles and Blackstone quotes on 21 Nov"></textarea></div>
      <div><label>Relationship manager</label><select name="rm_user_id" required>${mem.map((m) => `<option value="${m.id}">${esc(m.name || m.email)} · ${esc(m.email)}</option>`).join("")}</select></div>
      <div class="row"><button class="btn primary">Verify and send</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
      (m) => { m.querySelector("#mhf").onsubmit = (e) => { e.preventDefault(); const b = Object.fromEntries(new FormData(e.target));
        guard(async () => { const r = await post(`/api/handovers/${el.dataset.id}/email`, b); closeModal();
          const x = r.results[0]; toast(x ? (x.sent ? `Emailed to ${x.rm}` : `Released to ${x.rm}'s RM inbox (${x.error || "email not configured"})`) : "Released");
          if (x) window.open(`/api/newsletters/${x.newsletter_id}/html`, "_blank", "noopener"); render(); }); }; });
  }),
  savebrief: () => guard(async () => { await api("/api/config", { method: "PUT", body: { config: { setup_brief: document.getElementById("as_text").value } } }); toast("Description saved"); render(); }),
  approvebrief: (el) => guard(async () => {
    let rm = el.dataset.rm;
    if (!rm) { const m = (S.cache.members || [])[0]; if (!m || !confirm(`No RM assigned to this account. Release to ${m.name || m.email}?`)) return; rm = m.id; }
    await post(`/api/briefs/${el.dataset.id}/release`, { rm_user_id: rm }); toast("Approved and released to the RM"); render();
  }),
  approvehandover: (el) => guard(async () => {
    const note = prompt("How did you check this handover card? (recorded in the audit log)", "Checked sources, contacts and approach");
    if (!note) return;
    await post(`/api/handovers/${el.dataset.id}/approve`, { note }); toast("Handover card approved"); render();
  }),
  returnselected: () => guard(async () => {
    const ids = [...document.querySelectorAll(".sb_c:checked")].map((c) => c.value);
    if (!ids.length) return toast("Tick at least one item first", true);
    if (!confirm(`Move ${ids.length} item(s) back to Review & release? None will reach an RM until you release them again.`)) return;
    const r = await post("/api/briefs/return-to-review-bulk", { ids });
    toast(`${r.moved} moved back to review${r.skipped.length ? `, ${r.skipped.length} skipped` : ""}`, r.skipped.length > 0); render();
  }),
  undobatch: (el) => guard(async () => {
    const redo = (el.dataset.label || "").startsWith("Undid:");
    if (!confirm(redo ? "Redo this action?" : "Undo this action? The items go back to how they were before it. If a later action changed the same items, undo that one first.")) return;
    const r = await post(`/api/undo/${el.dataset.id}`);
    toast(redo ? "Redone" : `Undone: ${r.label}`); render();
  }),
  prepareall: () => guard(async () => { const r = await post("/api/briefs/prepare"); toast(`${r.prepared} brief${r.prepared === 1 ? "" : "s"} ready for review`); render(); }),
  releasebrief: (el) => guard(async () => {
    const id = el.dataset.id, rm = document.getElementById("rm_" + id).value;
    if (!rm) return toast("Choose the relationship manager first", true);
    await post(`/api/briefs/${id}/release`, { rm_user_id: rm, edits: { headline: document.getElementById("h_" + id).value, why_it_matters: document.getElementById("w_" + id).value, recommended_action: document.getElementById("n_" + id).value } });
    toast("Validated and released to the RM"); render();
  }),
  sendnews: () => guard(async () => {
    const r = await post("/api/newsletters/send");
    const msg = r.results.map((x) => `${x.items} item${x.items === 1 ? "" : "s"} for ${x.rm}: ${x.sent ? "emailed" : "prepared (" + (x.error || "email not configured") + ")"}`).join("; ");
    toast(msg || "Nothing to send"); if (r.results[0]) window.open(`/api/newsletters/${r.results[0].newsletter_id}/html`, "_blank", "noopener");
    render();
  }),
  rmrespond: (el) => {
    const v = el.dataset.v, id = el.dataset.id;
    const park = new Date(Date.now() + 14 * 864e5).toISOString().slice(0, 10);
    const conf = S.cache.confirmations || {}, modes = S.cache.outreachModes || {};
    const radios = (name, opts, def) => Object.entries(opts).map(([k, l]) => `<label class="row small" style="font-weight:500;margin:4px 0;color:var(--text)"><input type="radio" style="width:auto" name="${name}" value="${k}" ${k === def ? "checked" : ""} required> ${esc(l)}</label>`).join("");
    modal(`<h2>${ACT_LABEL[v]}</h2><form id="mrf" class="stack">
      ${v === "actioned" ? `<div><label>What have you done, or will you do?</label>${radios("confirmation", conf, "followup")}</div>
        <div><label>Who does the outreach?</label>${radios("outreach", modes, "evolvworks")}
          <div class="hint">“Help me” puts this person into the EvolvWorks outreach queue with an approved sequence. “Myself” records that you are handling it.</div></div>` : ""}
      ${v === "parked" ? `<div><label>Hold until (we will bring it back to you)</label><input type="date" name="park_until" value="${park}" required></div>` : ""}
      ${v === "rejected" ? `<div><label>Why reject it?</label><select name="reason" required>${Object.entries(S.cache.rejectReasons || {}).map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join("")}</select>
        <div class="hint">“Information is incorrect” flags the sources and lowers the account's confidence.</div></div>` : ""}
      <div><label>Note (optional${v === "actioned" ? "; required only for “Accepted (see note)”" : ""})</label><textarea name="note" rows="2"></textarea></div>
      <div class="row"><button class="btn primary">Confirm</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
      (m) => { m.querySelector("#mrf").onsubmit = (e) => { e.preventDefault(); const b = Object.fromEntries(new FormData(e.target)); b.action = v;
        guard(async () => { const r = await post(`/api/briefs/${id}/respond`, b); closeModal();
          toast(v === "actioned" ? (b.outreach === "evolvworks" ? "Accepted. EvolvWorks will run the outreach; it is now in the Outreach queue." : "Accepted. Recorded that you are doing the outreach.") : `Recorded: ${ACT_LABEL[v]}.`);
          render(); }); }; });
  },
  copytpl: (el) => { const card = el.closest(".card").parentElement.closest(".card") || el.closest(".card"); const subj = [...card.querySelectorAll("div")].find((d) => d.textContent.startsWith("Subject:")); const body = card.querySelector(".msg");
    navigator.clipboard.writeText((subj ? subj.textContent + "\n\n" : "") + (body ? body.textContent : "")).then(() => toast("Email copied"), () => toast("Copy failed", true)); },
  sharepreview: (el) => guard(async () => {
    const r = await post("/api/newsletters/share", { style: el.dataset.v, country: S.country || null });
    try { await navigator.clipboard.writeText(r.url); } catch (e) { /* clipboard blocked */ }
    modal(`<h2>Preview link ready</h2><p class="small muted">Anyone with this link can view this frozen copy of the email (read-only; the buttons lead to the RM inbox). Withdraw it by deleting the shared newsletter in Governance → Audit if needed.</p><input value="${esc(r.url)}" data-select="1"><div class="row" style="margin-top:10px"><a class="btn primary" href="${esc(r.url)}" target="_blank" rel="noopener">Open</a><button class="btn" data-close="1">Close</button></div>`);
  }),
  checklinks: (el) => guard(async () => { el.disabled = true; el.textContent = "Checking…"; const b = await post(`/api/briefs/${el.dataset.id}/check-links`); toast(b.links_broken ? `${b.links_broken} broken link(s) found` : "All links open"); render(); }),
  withhold: (el) => guard(async () => { const note = prompt("Why should this NOT go to the RM? (kept for the record)"); if (!note) return; await post(`/api/briefs/${el.dataset.id}/withhold`, { note }); toast("Held back: not pushed to the RM"); render(); }),
  emailhandover: (el) => guard(async () => {
    const mem = (await api("/api/delivery/members")).members;
    modal(`<h2>Verify and email to the RM</h2><p class="small muted">A person must check the card before it leaves the system. The RM receives it by email${""} with <b>Accept</b>, <b>Hold</b> and <b>Reject</b> buttons, and their answer updates this lead and the tracker.</p>
      <form id="mhf" class="stack">
      <label class="row small" style="font-weight:500"><input type="checkbox" style="width:auto" required> I opened the sources and they support the buying signals</label>
      <label class="row small" style="font-weight:500"><input type="checkbox" style="width:auto" required> The contacts are verified and their titles are current</label>
      <label class="row small" style="font-weight:500"><input type="checkbox" style="width:auto" required> The recommended approach and questions are accurate</label>
      <div><label>Verification note (recorded in the audit log)</label><textarea name="verification_note" rows="2" required placeholder="e.g. Checked IIFL Finance articles and Blackstone quotes on 21 Nov"></textarea></div>
      <div><label>Relationship manager</label><select name="rm_user_id" required>${mem.map((m) => `<option value="${m.id}">${esc(m.name || m.email)} · ${esc(m.email)}</option>`).join("")}</select></div>
      <div class="row"><button class="btn primary">Verify and send</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
      (m) => { m.querySelector("#mhf").onsubmit = (e) => { e.preventDefault(); const b = Object.fromEntries(new FormData(e.target));
        guard(async () => { const r = await post(`/api/handovers/${el.dataset.id}/email`, b); closeModal();
          const x = r.results[0]; toast(x ? (x.sent ? `Emailed to ${x.rm}` : `Released to ${x.rm}'s RM inbox (${x.error || "email not configured"})`) : "Released");
          if (x) window.open(`/api/newsletters/${x.newsletter_id}/html`, "_blank", "noopener"); render(); }); }; });
  }),
  savebrief: () => guard(async () => { await api("/api/config", { method: "PUT", body: { config: { setup_brief: document.getElementById("as_text").value } } }); toast("Description saved"); render(); }),
  approvebrief: (el) => guard(async () => {
    let rm = el.dataset.rm;
    if (!rm) { const m = (S.cache.members || [])[0]; if (!m || !confirm(`No RM assigned to this account. Release to ${m.name || m.email}?`)) return; rm = m.id; }
    await post(`/api/briefs/${el.dataset.id}/release`, { rm_user_id: rm }); toast("Approved and released to the RM"); render();
  }),
  approvehandover: (el) => guard(async () => {
    const note = prompt("How did you check this handover card? (recorded in the audit log)", "Checked sources, contacts and approach");
    if (!note) return;
    await post(`/api/handovers/${el.dataset.id}/approve`, { note }); toast("Handover card approved"); render();
  }),
  prepareall: () => guard(async () => { const r = await post("/api/briefs/prepare"); toast(`${r.prepared} brief${r.prepared === 1 ? "" : "s"} ready for review`); render(); }),
  releasebrief: (el) => guard(async () => {
    const id = el.dataset.id, rm = document.getElementById("rm_" + id).value;
    if (!rm) return toast("Choose the relationship manager first", true);
    await post(`/api/briefs/${id}/release`, { rm_user_id: rm, edits: { headline: document.getElementById("h_" + id).value, why_it_matters: document.getElementById("w_" + id).value, recommended_action: document.getElementById("n_" + id).value } });
    toast("Validated and released to the RM"); render();
  }),
  sendtorm: (el) => guard(async () => {
    const r = await post(`/api/briefs/${el.dataset.id}/send-to-rm`);
    toast(`Emailed to the RM (${r.email_count} of 10)`); render();
  }),
  sendnews: () => guard(async () => {
    const r = await post("/api/newsletters/send");
    const msg = r.results.map((x) => `${x.items} item${x.items === 1 ? "" : "s"} for ${x.rm}: ${x.sent ? "emailed" : "prepared (" + (x.error || "email not configured") + ")"}`).join("; ");
    toast(msg || "Nothing to send"); if (r.results[0]) window.open(`/api/newsletters/${r.results[0].newsletter_id}/html`, "_blank", "noopener");
    render();
  }),
  rmrespond: (el) => {
    const v = el.dataset.v, id = el.dataset.id;
    const park = new Date(Date.now() + 14 * 864e5).toISOString().slice(0, 10);
    modal(`<h2>${ACT_LABEL[v]}</h2><form id="mrf" class="stack">
      ${v === "parked" ? `<div><label>Hold until (remind me on)</label><input type="date" name="park_until" value="${park}" required></div>` : ""}
      ${v === "rejected" ? `<div><label>Why are you rejecting it?</label><select name="reason" required>${Object.entries(S.cache.rejectReasons || {}).map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join("")}</select>
        <div class="hint">“Information is incorrect” flags the sources as conflicting and lowers the account's confidence.</div></div>` : ""}
      <div><label>Note ${v === "rejected" ? "(what was wrong?)" : "(optional)"}</label><textarea name="note" rows="3"></textarea></div>
      <div class="row"><button class="btn primary">Confirm</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
      (m) => { m.querySelector("#mrf").onsubmit = (e) => { e.preventDefault(); const b = Object.fromEntries(new FormData(e.target)); b.action = v;
        guard(async () => { await post(`/api/briefs/${id}/respond`, b); closeModal(); toast(`Recorded: ${ACT_LABEL[v]}. Lead and tracker updated.`); render(); }); }; });
  },
  editstep: (el) => guard(async () => {
    const id = el.dataset.id, n = el.dataset.n, sub = document.getElementById(`sub_${id}_${n}`), body = document.getElementById(`body_${id}_${n}`);
    await post(`/api/outreach/${id}/edit`, { n: Number(n), subject: sub ? sub.value : null, body: body.value }); toast("Saved. It needs approval again."); render();
  }),
  profile: () => modal(`<h2>Your profile</h2><form id="mpf" class="stack"><div><label>Name</label><input name="name" value="${esc(S.me.user.name || "")}"></div>
    <div><label>Sign-in email</label><input name="email" type="email" value="${esc(S.me.user.email)}"></div>
    <div><label>New password (optional)</label><input name="new_password" type="password" autocomplete="new-password" minlength="10"><div class="hint">At least 10 characters, upper and lower case and a number. Other devices are signed out.</div></div>
    <div><label>Current password (required to save)</label><input name="password" type="password" autocomplete="current-password" required></div>
    <div class="row"><button class="btn primary">Save</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>
    <div style="border-top:1px solid var(--line);margin-top:14px;padding-top:12px"><b>My data</b><p class="small muted" style="margin:4px 0 8px">Download a copy of your personal data, or ask for your account to be deleted (handled by the workspace admin within 30 days). <a href="/legal/privacy" target="_blank" rel="noopener">Privacy Policy</a></p>
      <div class="row"><a class="btn sm" href="/api/me/export" download>Download my data (JSON)</a><button type="button" class="btn sm bad" data-act="deleteme">Request account deletion</button></div></div>`,
    (m) => { m.querySelector("#mpf").onsubmit = (e) => { e.preventDefault(); guard(async () => { await post("/api/me", Object.fromEntries(new FormData(e.target))); closeModal(); S.me = await api("/api/me"); toast("Profile saved"); render(); }); }; }),
  sentstep: (el) => guard(async () => { await post(`/api/outreach/${el.dataset.id}/sent`, { n: Number(el.dataset.n) }); toast("Logged as sent"); render(); }),
  replystep: (el) => guard(async () => { const s = prompt("Reply summary:"); if (s) { await post(`/api/outreach/${el.dataset.id}/reply`, { n: Number(el.dataset.n), summary: s }); toast("Reply logged; lead moved to Engaged"); render(); } }),
  copy: (el) => { const b = document.getElementById(`body_${el.dataset.id}_${el.dataset.n}`); const txt = b ? b.value : el.closest(".card").querySelector(".msg").textContent; navigator.clipboard.writeText(txt).then(() => toast("Copied"), () => toast("Copy failed", true)); },
  gencontent: (el) => guard(async () => {
    const [types, accounts] = await Promise.all([api("/api/content/types"), records("account", { limit: 500 })]);
    modal(`<h2>Generate content</h2><form id="mgf" class="stack"><div><label>Type</label><select name="type">${Object.entries(types).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select></div>
      <div><label>Account (optional)</label><select name="account_id"><option value="">None: industry-level</option>${accounts.map((a) => `<option value="${a.id}" ${el.dataset.acc === a.id ? "selected" : ""}>${esc(a.name)}</option>`).join("")}</select></div>
      <input type="hidden" name="opportunity_id" value="${esc(el.dataset.opp || "")}">
      <div class="grid g2"><div><label>Industry</label><input name="industry"></div><div><label>Persona</label><input name="persona" placeholder="e.g. Head of Operations"></div></div>
      <div><label>Brief</label><textarea name="brief" rows="3" placeholder="Angle, tone, length, call to action"></textarea></div>
      <div class="row"><button class="btn primary">Generate</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
      (m) => { m.querySelector("#mgf").onsubmit = (e) => { e.preventDefault(); const b = Object.fromEntries(new FormData(e.target)); closeModal(); startJob(post("/api/content/generate", b), "Generating content", () => { location.hash = "#/content"; render(); }); }; });
  }),
  approvecontent: (el) => guard(async () => { await patch(`/api/records/content/${el.dataset.id}`, { status: "approved" }); render(); }),
  archivecontent: (el) => guard(async () => { await patch(`/api/records/content/${el.dataset.id}`, { status: "archived" }); render(); }),
  openlead: (el) => guard(async () => {
    const [l, acts] = await Promise.all([api(`/api/records/lead/${el.dataset.id}`), records("activity", { parent_id: el.dataset.id })]);
    const stages = ["New", "Engaged", "Qualified", "Sales-ready", "Nurture", "Disqualified"];
    modal(`<div class="row between"><h2 style="margin:0">${esc(l.contact_name)}</h2>${stagePill(l.status)}</div><div class="small muted">${esc(l.contact_title || "")} · <a href="#/account/${l.account_id}" data-close="1">${esc(l.account_name)}</a> · ${tierPill(l.tier)} score ${l.icp_score ?? "—"}</div>
      <div class="grid g2 small" style="margin:12px 0"><div><b>Opportunity source:</b> ${esc(l.opportunity_source || "—")}</div><div><b>Outreach:</b> ${esc(l.outreach_status)} · <b>Response:</b> ${esc(l.response_status)}</div>
      <div><b>Engagement:</b> ${esc(l.engagement || "—")} ${l.last_engagement_at ? "(" + ago(l.last_engagement_at) + ")" : ""}</div><div><b>Qualification:</b> ${esc(l.qualification)} · <b>Conversion:</b> ${esc(l.conversion_stage)}</div></div>
      <form id="mlf" class="stack"><div class="grid g3"><div><label>Stage</label><select name="stage">${stages.map((s) => `<option ${l.status === s ? "selected" : ""}>${s}</option>`).join("")}</select></div>
        <div><label>Owner</label><input name="owner" value="${esc(l.owner || "")}"></div><div><label>Follow-up date</label><input type="date" name="follow_up_date" value="${esc(l.follow_up_date || "")}"></div></div>
        <div><label>Note (logged to history)</label><input name="note" placeholder="e.g. Call booked for Tuesday"></div>
        <div class="row"><button class="btn primary">Save</button><button type="button" class="btn" data-close="1">Close</button></div></form>
      <h3 style="margin-top:14px">Activity history</h3><div class="small">${acts.sort((a, b) => b.at - a.at).map((a) => `<div style="padding:4px 0;border-bottom:1px solid var(--line)">${new Date(a.at * 1000).toLocaleString()} · ${P("line", a.type)} ${esc(a.note)} <span class="faint">${esc(a.by)}</span></div>`).join("") || "None"}</div>`,
      (m) => { m.querySelector("#mlf").onsubmit = (e) => { e.preventDefault(); const fd = Object.fromEntries(new FormData(e.target));
        guard(async () => {
          await patch(`/api/records/lead/${l.id}`, { owner: fd.owner, follow_up_date: fd.follow_up_date });
          if (fd.stage !== l.status) { const r = await post(`/api/leads/${l.id}/stage`, { stage: fd.stage, note: fd.note }); if (r.handover) toast("Qualified: sales handover card prepared"); }
          else if (fd.note) await post(`/api/leads/${l.id}/activity`, { type: "note", note: fd.note });
          closeModal(); render();
        }); }; });
  }),
  decide: (el) => guard(async () => { const note = el.dataset.v === "accepted" ? (prompt("Optional note for the record:") || "") : prompt("Reason (required):"); if (note === null || (el.dataset.v !== "accepted" && !note)) return; await post(`/api/handovers/${el.dataset.id}/decide`, { decision: el.dataset.v, note }); toast("Decision recorded"); render(); }),
  addmember: () => modal(`<h2>Add a user to this workspace</h2><form id="mmf" class="stack"><div><label>Email</label><input name="email" type="email" required></div><div><label>Name</label><input name="name"></div>
    <div><label>Role</label><select name="role">${["viewer", "sales", "analyst", "admin", "owner"].map((r) => `<option>${r}</option>`).join("")}</select></div>
    <div><label>Initial password (only for new users; share it privately). Leave blank for an RM who works from email only.</label><input name="password" type="password" autocomplete="new-password" minlength="8"></div>
    <div class="row"><button class="btn primary">Add</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
    (m) => { m.querySelector("#mmf").onsubmit = (e) => { e.preventDefault(); guard(async () => { await post("/api/members", Object.fromEntries(new FormData(e.target))); closeModal(); toast("User added"); render(); }); }; }),
  renamemember: (el) => guard(async () => { const name = prompt("Name to show (for RMs, first name only):", el.dataset.n || ""); if (!name) return; await api(`/api/members/${el.dataset.id}`, { method: "PATCH", body: { name } }); toast("Renamed"); render(); }),
  rmmember: (el) => guard(async () => { if (confirm("Remove this user from the workspace?")) { await api(`/api/members/${el.dataset.id}`, { method: "DELETE" }); render(); } }),
  retention: () => guard(async () => { const r = await post("/api/retention/run"); toast(`Retention run: ${r.deleted_signals} old dismissed signals removed`); }),
  approveqc: (el) => guard(async () => { await post(`/api/briefs/${el.dataset.id}/approve`); toast("Approved. It now waits for RM allocation."); render(); }),
  allocate: () => guard(async () => {
    const items = [...document.querySelectorAll(".al_pick")].filter((x) => x.checked).map((x) => ({ brief_id: x.dataset.id, rm_user_id: document.querySelector(`.al_rm[data-id="${x.dataset.id}"]`).value }));
    if (!items.length) return toast("Select at least one item", true);
    if (items.some((i) => !i.rm_user_id)) return toast("Choose an RM for every selected item", true);
    const r = await post("/api/allocation", { items, mode: document.getElementById("al_kind").value, held_on: document.getElementById("al_date").value, attendees: document.getElementById("al_att").value, note: document.getElementById("al_note").value });
    toast(`${r.allocated.length} allocated and sent to the RM inbox${r.errors.length ? `; ${r.errors.length} failed: ${r.errors[0].error}` : ""}`, !!r.errors.length); render();
  }),
  testemail: () => guard(async () => { const to = prompt("Send a test email to:", S.me.user.email); if (!to) return; const r = await post("/api/email/test", { to }); toast(r.ok ? `Test email sent to ${r.to}` : r.error, !r.ok); render(); }),
  clearemail: () => guard(async () => { if (!confirm("Remove the email settings for this workspace? Email buttons will be disabled again.")) return; await api("/api/email/settings", { method: "DELETE" }); toast("Email settings removed"); render(); }),
  saverm: () => guard(async () => {
    const b = { confirmations: {}, outreach_modes: {}, allocation_mode: document.getElementById("ro_mode").value, allocation_day: document.getElementById("ro_day").value, email_style: document.getElementById("ro_style").value };
    document.querySelectorAll("[data-lbl]").forEach((x) => { b[x.dataset.lbl][x.dataset.k] = x.value; });
    await api("/api/delivery/settings", { method: "PUT", body: b }); toast("Saved. RMs see the new wording straight away."); render();
  }),
  resetrm: () => guard(async () => { if (!confirm("Reset the RM wording to the defaults?")) return; await api("/api/delivery/settings", { method: "PUT", body: { confirmations: {}, outreach_modes: {} } }); toast("Wording reset"); render(); }),
  emailsent: (el) => guard(async () => { const note = prompt(`Record that you sent the email${el.dataset.to ? " to " + el.dataset.to : ""}. Optional note (e.g. "sent from Outlook, cc'd my team lead"):`, ""); if (note === null) return; await post(`/api/briefs/${el.dataset.id}/email-sent`, { to: el.dataset.to, note }); toast("Recorded: email sent"); render(); }),
  rminstruct: (el) => guard(async () => { const text = prompt("Instruction to the EvolvWorks team (e.g. “Add the CFO as a contact”, “Draft a follow-up for after Diwali”):"); if (!text) return; await post(`/api/briefs/${el.dataset.id}/instruction`, { text }); toast("Instruction sent to the EvolvWorks team"); render(); }),
  pickrm: (el) => { S.filters.dirRm = el.dataset.id; render(); },
  insdone: (el) => guard(async () => { await post(`/api/briefs/${el.dataset.id}/instruction/${el.dataset.i}/done`); toast("Marked done"); render(); }),
  prepdsp: (el) => guard(async () => { const r = await post("/api/dispatches", { rm_user_id: el.dataset.rm, country: S.country || null, send: !!el.dataset.send }); toast(r.status === "sent" ? "Sent from the app and logged" : "Email prepared: copy it into Gmail or Outlook, then Mark as sent"); render(); }),
  copydsp: (el) => guard(async () => {
    const html = await fetch(`/api/dispatches/${el.dataset.id}/html`).then((r) => r.text());
    try { await navigator.clipboard.write([new ClipboardItem({ "text/html": new Blob([html], { type: "text/html" }), "text/plain": new Blob([el.closest("tr").querySelector("td").innerText], { type: "text/plain" }) })]); toast("Email copied: paste it into a new Gmail or Outlook message"); }
    catch (e) { window.open(`/api/dispatches/${el.dataset.id}/html`, "_blank", "noopener"); toast("Copy blocked by the browser: the email opened in a new tab, select all and copy it there", true); }
  }),
  sentdsp: (el) => guard(async () => {
    let via = el.dataset.via, note = "";
    if (via !== "app") { via = (prompt("Sent from which mailbox? Type gmail or outlook", "gmail") || "").trim().toLowerCase(); if (!via) return; if (!["gmail", "outlook"].includes(via)) return toast("Type gmail or outlook", true); note = prompt("Optional note (e.g. sent from vishal@evolvworks.ai)", "") || ""; }
    await post(`/api/dispatches/${el.dataset.id}/sent`, { via, note }); toast("Logged as sent"); render();
  }),
  dlvdsp: (el) => guard(async () => {
    const o = el.dataset.o; const note = prompt(o === "confirmed" ? "How did the RM confirm? (optional, e.g. 'replied', 'said so on a call')" : "What happened? (e.g. 'in quarantine', 'not in inbox or junk')", "");
    if (note === null) return; await post(`/api/dispatches/${el.dataset.id}/delivery`, { outcome: o, note }); toast(o === "confirmed" ? "Receipt confirmed" : "Marked not received: follow-up open"); render();
  }),
  cookieall: () => { setCookieChoice("all"); toast("Preferences will be remembered"); },
  cookieess: () => { setCookieChoice("essential"); toast("Only essential storage is used"); },
  cookieprefs: () => { try { localStorage.removeItem("aigtm_cookie_choice"); } catch (e) { /* ignore */ } cookieBanner(); },
  deleteme: () => guard(async () => { const note = prompt("Ask for your account and personal data to be deleted. Optional note:", ""); if (note === null) return; await post("/api/me/delete-request", { note }); closeModal(); toast("Request recorded. The workspace admin will handle it within 30 days."); }),
  setpw: (el) => guard(async () => { const pw = prompt(`Set a sign-in password for ${el.dataset.n}. At least 10 characters with upper and lower case and a number. Share it with them privately; they can change it in Profile.`); if (!pw) return; await post(`/api/members/${el.dataset.id}/password`, { password: pw }); toast("Password set. Their other sessions were signed out."); }),
  newdsr: () => modal(`<h2>Log a data subject request</h2><form id="mdf" class="stack">
      <div><label>From (name / email)</label><input name="subject" required></div>
      <div><label>Type</label><select name="type">${Object.entries({ access: "Access / copy of data", erasure: "Erasure", objection: "Objection / stop contacting", correction: "Correction", portability: "Portability", opt_out: "Opt out of sale/sharing (CCPA)" }).map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}</select></div>
      <div><label>Jurisdiction (sets the deadline)</label><select name="jurisdiction"><option>UK</option><option>Singapore</option><option>California / US</option><option>Other</option></select></div>
      <div><label>Notes (how it arrived, identity check)</label><textarea name="note" rows="2"></textarea></div>
      <div class="row"><button class="btn primary">Log request</button><button type="button" class="btn" data-close="1">Cancel</button></div></form>`,
    (m) => { m.querySelector("#mdf").onsubmit = (e) => { e.preventDefault(); guard(async () => { await post("/api/privacy/dsr", Object.fromEntries(new FormData(e.target))); closeModal(); toast("Request logged with its deadline"); render(); }); }; }),
  closedsr: (el) => guard(async () => { const o = prompt("Outcome (e.g. 'Data exported and sent', 'Erased', 'Identity not verified'):", "Completed"); if (!o) return; await post(`/api/privacy/dsr/${el.dataset.id}/close`, { outcome: o }); toast("Closed"); render(); }),
  pvsearch: () => guard(async () => {
    const q = document.getElementById("pv_q").value; const r = await api("/api/privacy/search?q=" + encodeURIComponent(q)); const box = document.getElementById("pv_res");
    box.innerHTML = r.results.length ? `<table>${r.results.map((x) => x.suppressed ? `<tr><td><b>${esc(x.name)}</b><div class="small faint">${esc(x.organisation || "")}</div></td><td colspan="2">${P("line", "On suppression list")}</td></tr>`
      : `<tr><td><b>${esc(x.name)}</b>${x.do_not_contact ? " " + P("bad", "do not contact") : ""}<div class="small faint">${esc(x.title || "")} · ${esc(x.organisation || "")}</div><div class="small faint">${x.leads} lead record(s)</div></td>
        <td><div class="row" style="gap:4px;flex-wrap:wrap"><a class="btn sm" href="/api/privacy/contact/${x.contact_id}/export" download>Export</a><button class="btn sm" data-act="pvsuppress" data-id="${x.contact_id}">Stop contact</button><button class="btn sm bad" data-act="pverase" data-id="${x.contact_id}" data-n="${esc(x.name)}">Erase</button></div></td></tr>`).join("")}</table>` : '<p class="muted small">No match.</p>';
  }),
  pvsuppress: (el) => guard(async () => { if (!confirm("Stop all contact with this person? Outreach is stopped and they are added to the suppression list.")) return; await post(`/api/privacy/contact/${el.dataset.id}/suppress`, { reason: "objection" }); toast("Contact stopped and suppressed"); ACT.pvsearch(); }),
  pverase: (el) => guard(async () => { const t = prompt(`Permanently erase ${el.dataset.n} and their leads, outreach and activity? This cannot be undone. A minimal suppression entry is kept so they are not re-added. Type ERASE to confirm.`); if (t !== "ERASE") return; const r = await post(`/api/privacy/contact/${el.dataset.id}/erase`, { confirm: "ERASE", reason: "erasure request" }); toast(`Erased (${r.records_removed} records)`); ACT.pvsearch(); }),
  runretention: () => guard(async () => { const r = await post("/api/privacy/retention/run"); toast(`Retention run: ${r.contacts} contacts, ${r.signals} signals, ${r.email_logs} email copies removed`); render(); }),
  runbackup: () => guard(async () => { const r = await post("/api/privacy/backup"); toast(r.latest ? "Backup saved: " + r.latest : "Backups are managed by the database provider"); render(); }),
  genplan: () => startJob(post("/api/plan/generate"), "Generating plan"),
};
const ACT_CHANGE = {
  oppstatus: (el) => guard(async () => { await patch(`/api/records/opportunity/${el.dataset.id}`, { status: el.value }); render(); }),
  reassign: (el) => guard(async () => { await post(`/api/briefs/${el.dataset.id}/reassign`, { rm_user_id: el.value }); toast("Reassigned to " + el.options[el.selectedIndex].text); render(); }),
  planstatus: (el) => guard(async () => { const p = S.cache.plan; p.phases[el.dataset.p].items[el.dataset.i].status = el.value; await patch(`/api/records/plan/${p.id}`, { phases: p.phases }); toast("Saved"); }),
};
AFTER.governance = ((prev) => () => {
  if (prev) prev();
  const f = document.getElementById("emf"); if (!f) return;
  const prov = document.getElementById("em_prov");
  prov.onchange = () => { const p = (S.cache.emailPresets || {})[prov.value]; if (!p) return; if (p.host) document.getElementById("em_host").value = p.host; document.getElementById("em_port").value = p.port; if (p.user) document.getElementById("em_user").value = p.user; };
  f.onsubmit = (e) => { e.preventDefault(); const b = Object.fromEntries(new FormData(f)); b.starttls = b.starttls === "1"; b.port = Number(b.port);
    guard(async () => { await api("/api/email/settings", { method: "PUT", body: b }); toast("Email settings saved. Send a test email to check them."); render(); }); };
})(AFTER.governance);
// Re-render the current page without reloading the saved config, so unsaved edits stay.
function rerenderKeepDraft() { S.keepDraft = true; render(); }

document.addEventListener("click", (e) => {
  const go = e.target.closest("[data-go]");
  if (go && !e.target.closest("a,button,input,select")) { location.hash = go.dataset.go; return; }
  const el = e.target.closest("[data-act]");
  if (el && ACT[el.dataset.act]) { e.preventDefault(); ACT[el.dataset.act](el, e); }
});
document.addEventListener("change", (e) => {
  const el = e.target.closest("[data-act-change]");
  if (el && ACT_CHANGE[el.dataset.actChange]) ACT_CHANGE[el.dataset.actChange](el);
});
window.closeModal = closeModal;
boot();

// Delegated handlers (replaces inline onclick attributes so the Content-Security-Policy can forbid inline scripts).
document.addEventListener("click", (e) => {
  const t = e.target && e.target.closest ? e.target : null;
  if (!t) return;
  if (t.closest("[data-close]")) closeModal();
  const sel = t.closest("[data-select]");
  if (sel && sel.select) sel.select();
});
