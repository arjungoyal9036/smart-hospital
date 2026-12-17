/* CityCare · Ward Ledger — single-page front end for the Smart Hospital Platform.
   Talks ONLY to the API gateway (/api/<api>/...). Every request carries the user's JWT; every error shows the
   correlation id so support can find the trace. Synthetic data only. */
"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const title = (s) => String(s || "").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
const money = (x) => "₹" + Number(x || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const when = (iso) => { if (!iso) return "–"; const d = new Date(iso.length <= 16 ? iso : iso); return d.toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }); };
const ago = (iso) => { if (!iso) return ""; const s = (Date.now() - new Date(iso).getTime()) / 1000; return s < 60 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`; };
const today = () => new Date().toISOString().slice(0, 10);
const tomorrow = () => new Date(Date.now() + 864e5).toISOString().slice(0, 10);

/* ------------------------------------------------------------------ icons (24px stroke set, drawn for this app) */
const ICONS = {
  logo: '<path d="M9 3h6v6h6v6h-6v6H9v-6H3V9h6z"/><path d="M3 12h4l1.5-2.5 2 5 1.5-2.5H21" stroke-width="1.5"/>',
  sparkles: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 3v4M21 5h-4M5 17v4M7 19H3"/>',
  calendar: '<rect x="3" y="4.5" width="18" height="17" rx="2.5"/><path d="M16 2.5v4M8 2.5v4M3 10h18"/><path d="M8 14h.01M12 14h.01M16 14h.01M8 18h.01M12 18h.01"/>',
  flask: '<path d="M9 3h6M10 3v6.5L4.6 18.8A1.6 1.6 0 0 0 6 21.2h12a1.6 1.6 0 0 0 1.4-2.4L14 9.5V3"/><path d="M7.2 15h9.6"/>',
  receipt: '<path d="M5 2.5h14v19l-3-2-2 2-2-2-2 2-2-2-3 2z"/><path d="M9 7.5h6M9 11.5h6M9 15.5h4"/>',
  inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5h13L22 12v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-6z"/>',
  sliders: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
  desk: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8"/>',
  stetho: '<path d="M5 3H4v5a5 5 0 0 0 10 0V3h-1"/><path d="M9 13v1a6 6 0 0 0 12 0v-2"/><circle cx="21" cy="10" r="2"/>',
  activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
  bed: '<path d="M2 4v16M2 8h17a3 3 0 0 1 3 3v9M2 16h20M6 8v8"/><circle cx="7" cy="11.5" r="1.5"/>',
  alert: '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
  check: '<circle cx="12" cy="12" r="9.5"/><path d="m8 12 2.7 2.7L16 9.5"/>',
  tick: '<path d="M20 6 9 17l-5-5"/>',
  clipboard: '<rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2M8 12h8M8 16h5"/>',
  pill: '<path d="M10.5 20.5a5 5 0 0 1-7-7l10-10a5 5 0 0 1 7 7z"/><path d="m8.5 8.5 7 7"/>',
  package: '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="m3 8 9 5 9-5M12 13v8"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h8"/>',
  shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',
  dashboard: '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
  bot: '<path d="M12 8V4M8 4h8"/><rect x="3" y="8" width="18" height="12" rx="3"/><path d="M9 13v2M15 13v2M1 13v3M23 13v3"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  clock: '<circle cx="12" cy="12" r="9.5"/><path d="M12 7v5l3 2"/>',
  heart: '<path d="M19 14c1.5-1.5 3-3.2 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.8 0-3 .5-4.5 2-1.5-1.5-2.7-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4 3 5.5l7 7z"/><path d="M3.5 12h4l1.5-3 3 6 1.5-3h7"/>',
  send: '<path d="M22 2 11 13M22 2l-7 20-4-9-9-4z"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  chevron: '<path d="m9 18 6-6-6-6"/>',
  arrow: '<path d="M5 12h14M13 5l7 7-7 7"/>',
  back: '<path d="M19 12H5M11 19l-7-7 7-7"/>',
  server: '<rect x="2" y="3" width="20" height="7" rx="2"/><rect x="2" y="14" width="20" height="7" rx="2"/><path d="M6 6.5h.01M6 17.5h.01"/>',
  zap: '<path d="M13 2 3 14h9l-1 8 10-12h-9z"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  user: '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
  mail: '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 6-10 7L2 6"/>',
  chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  thermo: '<path d="M14 14.8V4a2 2 0 0 0-4 0v10.8a4 4 0 1 0 4 0z"/>',
  lungs: '<path d="M12 4v8M12 12c-2 0-3-2-5-2-2.5 0-4 4-4 8 0 2 1 3 3 3 3 0 4-2 4-5v-1M12 12c2 0 3-2 5-2 2.5 0 4 4 4 8 0 2-1 3-3 3-3 0-4-2-4-5v-1"/>',
  drop: '<path d="M12 2.7 6.3 8.4a8 8 0 1 0 11.4 0z"/>',
  gauge: '<path d="M12 14l4-4"/><path d="M3.3 19a10 10 0 1 1 17.4 0"/>',
  trend: '<path d="m23 6-9.5 9.5-5-5L1 18"/><path d="M17 6h6v6"/>',
  rupee: '<path d="M6 3h12M6 8h12M6 13l8.5 8M6 13h3a5 5 0 0 0 0-10"/>',
  network: '<circle cx="12" cy="5" r="2.5"/><circle cx="5" cy="19" r="2.5"/><circle cx="19" cy="19" r="2.5"/><path d="M12 7.5v4M12 11.5 5 16.5M12 11.5l7 5"/>',
  keyboard: '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M6 9h.01M10 9h.01M14 9h.01M18 9h.01M7 15h10"/>',
  lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  layers: '<path d="m12 2 10 5-10 5L2 7z"/><path d="m2 17 10 5 10-5M2 12l10 5 10-5"/>',
  bolt: '<circle cx="12" cy="12" r="9.5"/><path d="M12 7v5l-2 3"/>',
};
const ic = (n, cls = "") => `<svg class="ico ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n] || ICONS.sparkles}</svg>`;
const hue = (s) => { let h = 0; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) % 360; return h; };
const initials = (n) => String(n || "?").split(" - ").pop().replace(/^(Dr\.?|Nurse)\s+/i, "").split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
const avatar = (name, cls = "", seed = name) => `<span class="av ${cls}" style="--h:${hue(seed)}">${esc(initials(name))}</span>`;
const pid = (id) => id ? `<span class="pid"><span class="av sm" style="--h:${hue(id)}">${ic("user")}</span>${esc(id)}</span>` : "–";
const ring = (pct, { size = 48, stroke = 5, label = null } = {}) => {
  const r = (size - stroke) / 2, c = 2 * Math.PI * r, p = Math.max(0, Math.min(1, pct));
  return `<svg class="ring" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}"><circle class="bg" cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke-width="${stroke}"/>
    <circle class="fg" cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke-width="${stroke}" stroke-linecap="round" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - p)}" transform="rotate(-90 ${size / 2} ${size / 2})"/>
    <text x="50%" y="50%" text-anchor="middle" dominant-baseline="central">${label ?? Math.round(p * 100) + "%"}</text></svg>`;
};
/* KPI strip: [{label, value, icon, tone, sub, ring}] */
const kpis = (items) => `<div class="kpis">${items.map((k) => `<div class="kpi-tile tone-${k.tone || "teal"}"><div class="k-ico">${ic(k.icon || "activity")}</div>
  <div><div class="k-v">${k.value}</div><div class="k-l">${esc(k.label)}</div>${k.sub ? `<div class="k-s">${k.sub}</div>` : ""}</div>${k.ring != null ? `<div class="k-ring">${ring(k.ring)}</div>` : ""}</div>`).join("")}</div>`;
const skeleton = () => `<div class="page-head"><div class="title"><div class="sk" style="width:46px;height:46px;border-radius:14px"></div><div><div class="sk" style="width:220px;height:26px"></div><div class="sk" style="width:340px;height:14px;margin-top:10px"></div></div></div></div>
  <div class="kpis">${"<div class='sk' style='height:78px;border-radius:14px'></div>".repeat(4)}</div><div class="grid g-side"><div class="sk" style="height:320px;border-radius:14px"></div><div class="sk" style="height:320px;border-radius:14px"></div></div>`;

// At the gateway the APIs live under /api/<api>/...; behind Azure API Management the UI is served at /app/
// and each API is its own APIM API at /<api>/... (APIM forwards to the gateway's /api/<api>/...).
const API_BASE = location.pathname.startsWith("/app") ? "" : "/api";
const S = { token: sessionStorage.getItem("sh.token"), user: JSON.parse(sessionStorage.getItem("sh.user") || "null"), timers: [] };

/* ------------------------------------------------------------------ API */
class ApiError extends Error { constructor(status, code, message, ref) { super(message); Object.assign(this, { status, code, ref }); } }
async function api(method, path, body, { raw = false } = {}) {
  const headers = { accept: "application/json" };
  if (S.token) headers.authorization = "Bearer " + S.token;
  if (body !== undefined) headers["content-type"] = "application/json";
  const r = await fetch(API_BASE + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const ref = r.headers.get("x-correlation-id");
  if (r.status === 401 && S.token) { logout(); throw new ApiError(401, "AUTH_REQUIRED", "Your session has ended. Please sign in again.", ref); }
  if (raw) { if (!r.ok) throw new ApiError(r.status, "ERROR", "Download failed", ref); return r; }
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  if (!r.ok) {
    const e = data?.error || {};
    throw new ApiError(r.status, e.code || "ERROR", e.message || data?.detail || `Request failed (${r.status})`, e.correlation_id || ref);
  }
  return data;
}
/* Navigation cache (stale-while-revalidate): while a screen renders after navigation, GETs answered in the last
   60 s come straight from memory; the router then refetches them in the background and re-renders only if the
   data changed. Any write clears the cache, so the user never sees their own change missing. */
const CACHE = new Map(); let NAV = null;
function GET(p) {
  const c = CACHE.get(p);
  if (NAV && c && Date.now() - c.t < 60000) { NAV.add(p); return Promise.resolve(JSON.parse(c.j)); }
  return api("GET", p).then((v) => { CACHE.set(p, { t: Date.now(), j: JSON.stringify(v) }); return v; });
}
const POST = (p, b = {}) => { CACHE.clear(); return api("POST", p, b); }, PUT = (p, b = {}) => { CACHE.clear(); return api("PUT", p, b); };

function toast(msg, { err = false, ref = null } = {}) {
  const t = document.createElement("div");
  t.className = "toast" + (err ? " err" : "");
  t.innerHTML = `<span class="t-ico">${ic(err ? "x" : "tick")}</span><div>${esc(msg)}${ref ? `<span class="ref">ref ${esc(ref)}</span>` : ""}</div>`;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), err ? 7000 : 3500);
}
const fail = (e) => { console.error(e?.stack || e); toast(e.message || String(e), { err: true, ref: e.ref }); };
async function run(btn, fn) { // disable a button while an action runs; surface errors with the correlation id
  if (btn) { btn.disabled = true; btn.classList.add("busy"); }
  try { return await fn(); } catch (e) { fail(e); } finally { if (btn) { btn.disabled = false; btn.classList.remove("busy"); } }
}

function modal(html, mount) {
  const bg = document.createElement("div");
  bg.className = "modal-bg";
  bg.innerHTML = `<div class="modal" role="dialog" aria-modal="true">${html}</div>`;
  const close = () => bg.remove();
  bg.addEventListener("click", (e) => { if (e.target === bg) close(); });
  document.body.appendChild(bg);
  $$("[data-close]", bg).forEach((b) => (b.onclick = close));
  mount?.(bg.firstElementChild, close);
  return close;
}

/* ------------------------------------------------------------------ shared fragments */
const chip = (txt, kind = "") => `<span class="chip ${kind}${kind && kind !== "outline" ? " dot" : ""}">${esc(txt)}</span>`;
const STATUS_KIND = { booked: "info", checked_in: "brass", in_consultation: "ai", completed: "ok", cancelled: "", no_show: "bad", open: "info", closed: "ok",
  pending_review: "brass", approved: "ok", adjusted: "ok", overridden: "warn", rejected: "bad", dispensed: "ok", issued: "info", paid: "ok", partially_paid: "brass",
  sent: "ok", failed: "bad", pending: "brass", detected: "bad", acknowledged: "ok", ready: "ok", needs_info: "warn", submitted: "info", expired: "bad",
  admitted: "info", discharged: "ok", ordered: "brass", received: "brass", in_progress: "info", partial: "info", sample_collected: "brass", resulted: "ok", late: "bad", prechecked: "info", review_ready: "ai", draft: "ai", released: "ok" };
const NEEDS_RX_DECISION = ["pending_review", "review_ready"];
const st = (s) => chip(title(s), STATUS_KIND[s] || "");
const sources = (list) => list?.length ? `<div class="sources">${list.map((s) => chip(typeof s === "string" ? s : `${s.id}${s.section ? " · " + s.section : ""}`)).join("")}</div>` : "";
const aiLabel = (extra = "AI-generated · decision support only") => `<span class="ai-label">${esc(extra)}</span>`;
const empty = (msg, icon = "inbox") => `<div class="empty"><span class="e-ico">${ic(icon)}</span><div>${esc(msg)}</div></div>`;
const head = (h, sub = "", right = "") => `<div class="page-head"><div class="title"><div class="pg-ico">${ic(S.view?.ic || "sparkles")}</div><div><div class="eyebrow">${esc(new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" }))}</div><h1>${esc(h)}</h1>${sub ? `<div class="sub">${sub}</div>` : ""}</div></div><div class="row">${right}</div></div>`;
function every(ms, fn) { const id = setInterval(() => { if (document.hidden) return; fn(); }, ms); S.timers.push(id); }

/* ------------------------------------------------------------------ login */
const PERSONAS = [
  ["Patients", [["patient", "Asha Verma", "Patient · P-1001", "#0b8a7a"], ["patient2", "Rohan Mehta", "Patient · P-1002", "#0e7490"]]],
  ["Care team", [["doctor", "Dr. Kabir Banerjee", "General Medicine · D-01", "#6d3fe0"], ["derm", "Dr. Varun Menon", "Dermatology · D-03", "#9333ea"],
    ["nurse", "Nurse Joseph", "Ward & triage", "#2563eb"], ["lab", "Fatima", "Laboratory", "#0d9488"], ["pharmacist", "Anil", "Pharmacy", "#ea580c"]]],
  ["Operations", [["reception", "Kavya", "Front desk", "#b26b00"], ["billing", "Grace", "Billing & insurance", "#7c5c2e"],
    ["admin", "Dr. Rao", "Hospital administrator", "#334155"], ["sre", "On-call SRE", "Mission control", "#0f172a"]]],
];
function renderLogin() {
  applyTheme(null);
  $("#app").innerHTML = `
  <div class="login">
    <aside class="login-hero">
      <div class="aurora"></div>
      <div class="brand"><div class="brand-mark"><svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICONS.logo}</svg></div><div class="brand-name">CityCare<small>Smart Hospital Platform</small></div></div>
      <div>
        <h1>Care that runs smoothly, <em>with people in charge.</em></h1>
        <p class="lede" style="margin-top:14px">Appointments, records, lab, pharmacy, beds and billing in one place. AI agents draft, check and explain; clinicians approve every decision that matters.</p>
      </div>
      <div class="hero-feats">
        <div class="hero-feat"><b>10</b><span>microservices</span></div>
        <div class="hero-feat"><b>8</b><span>AI agents with guardrails</span></div>
        <div class="hero-feat"><b>12</b><span>live alert rules</span></div>
      </div>
      <div class="hero-stage">
        <div class="float-card" style="left:0;top:6px"><div class="row"><span class="av sm ai">${ic("sparkles")}</span><span class="fc-title">Triage suggestion</span><span class="spacer"></span><span class="chip warn dot">Level 3</span></div>
          <div class="muted" style="margin-top:6px">Fever and cough for two days → <b>General Medicine</b>. Protocol §2.4 cited. Nurse confirms.</div></div>
        <div class="float-card" style="right:0;top:118px"><div class="row"><span class="av sm" style="--h:0;background:linear-gradient(135deg,#f87171,#dc2626)">${ic("alert")}</span><span class="fc-title">Critical value · K 6.9</span></div>
          <div class="muted" style="margin-top:6px">Doctor paged in 0.5 s · acknowledged in 41 s.</div><div class="meter" style="margin-top:8px"><i style="width:18%"></i></div></div>
      </div>
      <div class="fine">${ic("shield", "sm")} Demonstration system. All patients, staff and records are synthetic. Not for clinical use.</div>
    </aside>
    <main class="login-main">
      <div class="eyebrow">${ic("user", "sm")} Demo sign-in</div>
      <h2>Who are you today?</h2>
      <div class="muted">Pick a persona to sign in. Each one sees only its own workspace; the API enforces every role.</div>
      ${PERSONAS.map(([g, list]) => `<div class="persona-group"><div class="eyebrow">${g}</div><div class="bands">${list.map(([u, n, r, c]) => `
        <button class="band" data-u="${u}" style="--band:${c}">
          <span class="av" style="background:linear-gradient(135deg, ${c}, color-mix(in srgb, ${c} 55%, #000))">${esc(initials(n))}</span>
          <span class="who"><b>${esc(n)}</b><span>${esc(r)}</span></span><span class="go">${ic("arrow", "sm")}</span>
        </button>`).join("")}</div></div>`).join("")}
      <details class="login-manual"><summary>${ic("keyboard", "sm")} Sign in with a username and password</summary>
        <form class="login-form" id="lf">
          <label class="f">Username<input class="i" name="u" autocomplete="username" required></label>
          <label class="f">Password<input class="i" name="p" type="password" autocomplete="current-password" required></label>
          <button class="btn primary">Sign in</button>
        </form>
        <div class="faint" style="font-size:12px;margin-top:8px">Every demo account uses the password <span class="mono">CityCare@2026</span>.</div></details>
      <div class="login-note">${ic("sparkles", "sm")} Tip: open two windows, a patient booking in one and reception or the SRE console in the other, and watch the events flow.</div>
    </main>
  </div>`;
  $$(".band").forEach((b) => (b.onclick = () => login(b.dataset.u, "CityCare@2026", b)));
  $("#lf").onsubmit = (e) => { e.preventDefault(); const f = new FormData(e.target); login(f.get("u"), f.get("p")); };
}
async function login(u, p, btn) {
  await run(btn, async () => {
    const r = await api("POST", "/identity/auth/login", { username: u, password: p });
    S.token = r.access_token; S.user = r.user;
    sessionStorage.setItem("sh.token", S.token); sessionStorage.setItem("sh.user", JSON.stringify(S.user));
    location.hash = "#/" + (VIEWS[S.user.role]?.[0]?.id || "");
    renderShell();
  });
}
function logout() {
  S.token = null; S.user = null; CACHE.clear(); sessionStorage.clear(); S.timers.forEach(clearInterval); S.timers = []; clearInterval(S.clock);
  location.hash = ""; renderLogin();
}

/* ------------------------------------------------------------------ theme */
function applyTheme(role) {
  const saved = localStorage.getItem("sh.theme");
  const dark = role ? (saved ? saved === "dark" : role === "sre") : false;
  document.body.classList.toggle("night", dark);
  const b = $("#theme"); if (b) b.innerHTML = ic(dark ? "sun" : "moon");
}
function toggleTheme() {
  localStorage.setItem("sh.theme", document.body.classList.contains("night") ? "light" : "dark");
  applyTheme(S.user.role); route();
}

/* ------------------------------------------------------------------ shell & router */
const ROLE_NAME = { patient: "Patient", receptionist: "Front desk", nurse: "Nursing", doctor: "Clinician", lab_technician: "Laboratory", pharmacist: "Pharmacy",
  billing_officer: "Billing", administrator: "Administration", sre: "Site reliability" };
function renderShell() {
  const views = VIEWS[S.user.role] || [];
  const sub = `${ROLE_NAME[S.user.role] || title(S.user.role)}${S.user.patient_id ? " · " + S.user.patient_id : ""}${S.user.doctor_id ? " · " + S.user.doctor_id : ""}`;
  $("#app").innerHTML = `
  <div class="shell">
    <aside class="rail">
      <div class="brand"><div class="brand-mark"><svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICONS.logo}</svg></div><div class="brand-name">CityCare<small>${esc(ROLE_NAME[S.user.role] || "")} workspace</small></div></div>
      <div class="nav-label">Workspace</div>
      <nav class="menu">${views.map((v) => `<a href="#/${v.id}" data-v="${v.id}">${ic(v.ic)}<span>${esc(v.label)}</span><span class="count hidden" data-count="${v.id}"></span></a>`).join("")}</nav>
      <div class="rail-foot">
        <div class="rail-card safe"><div class="row nowrap" style="gap:8px;align-items:flex-start"><span class="ai-label" style="margin-top:2px"></span><div><b>Decision support only.</b> AI drafts are marked in violet and need a person to approve them.</div></div></div>
        <div class="me-card">${avatar(S.user.display, "", S.user.id || S.user.display)}<div class="who"><b>${esc(S.user.display)}</b><span>${esc(sub)}</span></div>
          <button class="icon-btn" id="logout" title="Sign out" aria-label="Sign out">${ic("logout")}</button></div>
      </div>
    </aside>
    <div class="col">
      <header class="topbar">
        <div class="crumbs">${ic("logo")}<span>CityCare</span>${ic("chevron")}<span>${esc(ROLE_NAME[S.user.role] || "")}</span>${ic("chevron")}<b id="crumb"></b></div>
        <button class="search-btn" id="search">${ic("search")}<span>Jump to…</span><kbd>Ctrl K</kbd></button>
        <span class="env-pill">${ic("shield", "sm")} Synthetic data</span>
        <span class="clock" id="clock"></span>
        <button class="icon-btn" id="bell" title="Things waiting for you" aria-label="Notifications">${ic("bell")}<span class="dot hidden"></span></button>
        <button class="icon-btn" id="theme" title="Light / dark" aria-label="Toggle theme"></button>
      </header>
      <main class="main" id="main"></main>
    </div>
  </div>`;
  applyTheme(S.user.role);
  $("#logout").onclick = logout;
  $("#theme").onclick = toggleTheme;
  $("#search").onclick = palette;
  $("#bell").onclick = () => { const v = $$("[data-count]").find((b) => !b.classList.contains("hidden")); location.hash = "#/" + (v ? v.dataset.count : views[0].id); };
  const tick = () => { const c = $("#clock"); if (c) c.textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); };
  clearInterval(S.clock); tick(); S.clock = setInterval(tick, 15000);
  route();
  badgeCounts();
}
async function route() {
  if (!S.user) return renderLogin();
  S.lastRoute = location.hash;
  S.timers.forEach(clearInterval); S.timers = [];
  const views = VIEWS[S.user.role] || [];
  const id = location.hash.replace(/^#\/?/, "").split("/")[0];
  const v = views.find((x) => x.id === id) || views[0];
  S.view = v;
  $$("nav.menu a").forEach((a) => a.classList.toggle("on", a.dataset.v === v.id));
  const crumb = $("#crumb"); if (crumb) crumb.textContent = v.label;
  document.title = `${v.label} · CityCare`;
  const main = $("#main"), hash = location.hash, first = main.firstElementChild;
  main.classList.remove("enter"); main.classList.add("loading");
  const sk = setTimeout(() => { if (main.firstElementChild === first) { main.classList.remove("loading"); main.innerHTML = skeleton(); } }, 180);
  const draw = async () => {
    try { await v.render(main, hash.split("/").slice(2)); } catch (e) { main.innerHTML = head(v.label) + `<div class="banner red"><span class="big">${ic("alert")}</span><div><b>${esc(e.message)}</b><div class="mono">${e.ref ? "ref " + esc(e.ref) : ""}</div></div></div>`; }
  };
  const hits = NAV = new Set();
  try { await draw(); } finally { NAV = null; clearTimeout(sk); main.classList.remove("loading"); }
  if (first !== main.firstElementChild) { main.scrollTop = 0; window.scrollTo(0, 0); void main.offsetWidth; main.classList.add("enter"); }
  if (!hits.size) return;
  // revalidate what came from the cache; repaint only if something changed and the user is still here and not typing
  const changed = (await Promise.all([...hits].map((p) => api("GET", p).then((val) => {
    const j = JSON.stringify(val), old = CACHE.get(p)?.j; CACHE.set(p, { t: Date.now(), j }); return j !== old;
  }).catch(() => false)))).some(Boolean);
  const typing = main.contains(document.activeElement) && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  if (changed && location.hash === hash && !typing && !$(".modal-bg")) { const y = window.scrollY; NAV = new Set(); try { await draw(); } finally { NAV = null; } window.scrollTo(0, y); }
}
const TQ = {};
function enhanceTables(main) {
  $$("table.t", main).forEach((t, i) => {
    const rows = $$(":scope > tbody > tr", t);
    if (t.dataset.tt || rows.length < 7) return;
    t.dataset.tt = 1;
    const key = `${S.view?.id}:${i}`, bar = document.createElement("div");
    bar.className = "tt-bar";
    bar.innerHTML = `<label class="tt-search">${ic("search", "sm")}<input placeholder="Filter ${rows.length} rows…  ( / )" value="${esc(TQ[key] || "")}" aria-label="Filter table"></label><span class="tt-count"></span>`;
    t.before(bar);
    const inp = $("input", bar), cnt = $(".tt-count", bar);
    const apply = () => {
      const q = (TQ[key] = inp.value.trim().toLowerCase()); let n = 0;
      rows.forEach((r) => { const hit = !q || r.textContent.toLowerCase().includes(q); r.hidden = !hit; n += hit; });
      cnt.textContent = q ? `${n} of ${rows.length}` : `${rows.length} rows`;
    };
    inp.oninput = apply; inp.onkeydown = (e) => { if (e.key === "Escape") { inp.value = ""; apply(); inp.blur(); } };
    apply();
  });
}
new MutationObserver(() => { const m = $("#main"); if (m) enhanceTables(m); }).observe(document.getElementById("app") || document.body, { childList: true, subtree: true });
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName)) { const i = $(".tt-search input"); if (i) { e.preventDefault(); i.focus(); } }
});
window.addEventListener("hashchange", () => { if (S.user && location.hash !== S.lastRoute) route(); });
async function badgeCounts() {
  const set = (id, n) => { const b = $(`[data-count="${id}"]`); if (b) { b.textContent = n; b.classList.toggle("hidden", !n); } };
  try {
    if (["doctor", "billing_officer"].includes(S.user.role)) set("approvals", (await GET("/agents/approvals")).length);
    if (S.user.role === "doctor") set("critical", (await GET("/lab/critical")).filter((a) => a.status !== "acknowledged").length);
    if (S.user.role === "pharmacist") set("queue", (await GET("/pharmacy/queue")).filter((q) => !["dispensed", "rejected"].includes(q.status)).length);
  } catch { /* badges are best-effort */ }
  $("#bell .dot")?.classList.toggle("hidden", !$$("[data-count]").some((b) => !b.classList.contains("hidden")));
}

/* ------------------------------------------------------------------ command palette (Ctrl+K) */
function palette() {
  if (!S.user || $(".palette")) return;
  const items = [...(VIEWS[S.user.role] || []).map((v) => ({ label: v.label, icon: v.ic, hint: "Go to", go: () => (location.hash = "#/" + v.id) })),
    { label: "Toggle light / dark theme", icon: "moon", hint: "Action", go: toggleTheme }, { label: "Sign out", icon: "logout", hint: "Action", go: logout }];
  modal(`<div class="p-wrap">${ic("search")}<input class="i" id="pq" placeholder="Search screens and actions…" autocomplete="off"></div><ul id="pl"></ul>
    <div class="p-foot"><span><kbd>↑</kbd> <kbd>↓</kbd> move</span><span><kbd>Enter</kbd> open</span><span><kbd>Esc</kbd> close</span></div>`, (m, close) => {
    m.classList.add("palette");
    let sel = 0, shown = items;
    const draw = () => {
      $("#pl", m).innerHTML = shown.map((x, i) => `<li class="${i === sel ? "on" : ""}" data-i="${i}">${ic(x.icon)}${esc(x.label)}<small>${x.hint}</small></li>`).join("") || `<li class="faint">No match</li>`;
      $$("li[data-i]", m).forEach((li) => (li.onclick = () => { close(); shown[+li.dataset.i].go(); }));
    };
    const q = $("#pq", m);
    q.oninput = () => { const t = q.value.toLowerCase(); shown = items.filter((x) => x.label.toLowerCase().includes(t)); sel = 0; draw(); };
    q.onkeydown = (e) => {
      if (e.key === "ArrowDown") { sel = Math.min(shown.length - 1, sel + 1); draw(); e.preventDefault(); }
      if (e.key === "ArrowUp") { sel = Math.max(0, sel - 1); draw(); e.preventDefault(); }
      if (e.key === "Enter" && shown[sel]) { close(); shown[sel].go(); }
      if (e.key === "Escape") close();
    };
    draw(); q.focus();
  });
}
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); palette(); }
  if (e.key === "Escape") $(".modal-bg")?.remove();
});

/* ================================================================== PATIENT */
const SUGGEST = [["calendar", "I need a skin doctor tomorrow morning"], ["clock", "What are the visiting hours?"], ["list", "Show my appointments"],
  ["x", "Cancel my appointment"], ["stetho", "I have a mild headache, which doctor should I see?"]];
async function viewAssistant(main) {
  const cid = sessionStorage.getItem("sh.conv") || `conv-${S.user.id}-${Date.now().toString(36)}`;
  sessionStorage.setItem("sh.conv", cid);
  const isPatient = S.user.role === "patient";
  main.innerHTML = head(isPatient ? "Your care assistant" : "Concierge assistant", "Book, change or cancel appointments and ask about the hospital. It can't diagnose, and it can always get you to a person.") + `
    <div class="grid g-side">
      <div class="card chat">
        <div class="chat-top"><span class="av lg ai">${ic("sparkles")}</span><div><b>CityCare Concierge</b><span class="online">Online · replies in seconds</span></div><span class="spacer"></span><span class="chip ai dot">AI · decision support</span></div>
        <div class="chat-log" id="log"></div>
        <div class="chat-sugg"><div class="quick" id="sugg">${SUGGEST.map(([i, s]) => `<button data-s="${esc(s)}">${ic(i, "sm")}${esc(s)}</button>`).join("")}</div></div>
        <form class="chat-in" id="cf"><input class="i" id="ct" placeholder="Type a message… e.g. 'Book a cardiologist next Monday afternoon'" maxlength="1000" autocomplete="off"><button class="btn primary" aria-label="Send">${ic("send")}Send</button></form>
      </div>
      <div class="stack">
        <div id="nextappt"></div>
        <div class="card"><h3>${ic("shield")} How this assistant works</h3>
          <ul class="howto muted">
            <li>${ic("tick")}<span>It shows options and <b>only books after you confirm</b>.</span></li>
            <li>${ic("alert")}<span>Urgent symptoms (chest pain, trouble breathing…) go straight to a nurse, never to a chatbot.</span></li>
            <li>${ic("lock")}<span>It won't diagnose or advise on medicines.</span></li>
            <li>${ic("file")}<span>Answers come from CityCare's own FAQ, with the source shown.</span></li>
          </ul>
        </div>
        <div class="card" style="border-color:color-mix(in srgb,var(--alert) 30%,var(--rule))"><h3 style="color:var(--alert)">${ic("heart")} Emergency</h3><div class="muted">If you feel very unwell, call <b class="mono" style="color:var(--ink)">1066</b> or come to the Emergency department, Block A, Ground floor.</div></div>
      </div>
    </div>`;
  if (isPatient) GET("/appointment/appointments").then((r) => {
    const next = (r.items || r).filter((a) => a.status === "booked").sort((a, b) => a.start.localeCompare(b.start))[0];
    const host = $("#nextappt"); if (!host) return;
    host.innerHTML = next ? `<div class="card next-appt"><div class="eyebrow" style="color:inherit">${ic("calendar", "sm")} Next appointment</div>
      <div class="big-date">${new Date(next.start).toLocaleDateString([], { weekday: "long", day: "numeric", month: "short" })}</div>
      <div>${new Date(next.start).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} · ${esc(title(next.department))} · ${esc(next.doctor_id)}</div></div>` : "";
  }).catch(() => {});
  const log = $("#log");
  const add = (cls, html) => {
    const row = document.createElement("div");
    const me = cls.startsWith("me");
    row.className = "msg-row " + (me ? "me" : "bot");
    row.innerHTML = (me ? avatar(S.user.display, "sm", S.user.id || S.user.display) : `<span class="av sm ai">${ic("sparkles")}</span>`) + `<div class="msg ${cls}">${html}</div>`;
    log.appendChild(row); log.scrollTop = log.scrollHeight; return row;
  };
  add("bot", `Hello ${esc(S.user.display.split(" - ").pop().split(" ")[0])} 👋 How can I help today?<div class="meta">${aiLabel("AI assistant")}</div>`);
  async function send(text) {
    if (!text.trim()) return;
    add("me", esc(text));
    $("#sugg")?.closest(".chat-sugg")?.classList.add("hidden");
    const wait = add("bot", `<span class="typing"><i></i><i></i><i></i></span>`);
    try {
      const r = await POST("/agents/chat", { text, conversation_id: cid });
      wait.remove();
      const cls = r.red_flag ? "red" : r.status === "blocked" ? "blocked" : "";
      const opts = (r.options || []).map((o, i) => `<button class="slot-opt" data-t="option ${i + 1}"><b>${i + 1}. ${esc(o.doctor_name || "")}</b><span>${ic("calendar", "sm")}${esc(when(o.start))}</span></button>`).join("");
      const conf = r.needs_input && !(r.options || []).length && /\byes\b/i.test(r.text || "") ? `<button class="yes" data-t="yes">${ic("tick", "sm")}Yes, confirm</button><button data-t="no">No</button>` : "";
      const m = add("bot " + cls, `${r.red_flag ? "<b>⚠ This may be an emergency.</b>" : ""}<div class="pre">${esc(r.text || "")}</div>${r.booked ? `<div style="margin-top:8px">${chip("Booked " + r.booked.id, "ok")}</div>` : ""}`
        + `${opts ? `<div class="quick slots">${opts}</div>` : conf ? `<div class="quick">${conf}</div>` : ""}${sources(r.sources)}`
        + `<div class="meta">${aiLabel(r.red_flag ? "Escalated to a nurse" : "AI assistant")}${r.request_id ? `<span class="mono">${esc(r.request_id)}</span>` : ""}</div>`);
      $$(".quick button", m).forEach((b) => (b.onclick = () => send(b.dataset.t)));
    } catch (e) { wait.remove(); add("bot blocked", `${esc(e.message)}<div class="meta mono">ref ${esc(e.ref || "")}</div>`); }
  }
  $$("#sugg button").forEach((b) => (b.onclick = () => send(b.dataset.s)));
  $("#cf").onsubmit = (e) => { e.preventDefault(); const t = $("#ct").value; $("#ct").value = ""; send(t); };
  $("#ct").focus();
}

async function viewMyAppointments(main) {
  const r = await GET("/appointment/appointments");
  const items = r.items || r;
  const up = items.filter((a) => a.status === "booked" || a.status === "checked_in").sort((a, b) => a.start.localeCompare(b.start));
  const past = items.filter((a) => !up.includes(a)).sort((a, b) => b.start.localeCompare(a.start));
  const stub = (a, isPast) => { const d = new Date(a.start); return `
    <div class="stub ${isPast ? "past" : ""}"><div class="day"><span>${d.toLocaleDateString([], { month: "short" })}</span><b>${d.getDate()}</b><span>${d.toLocaleDateString([], { weekday: "short" })}</span></div>
      <div class="body"><div class="row"><b>${esc(title(a.department))}</b><span class="spacer"></span>${st(a.status)}</div>
        <div class="muted row" style="gap:12px"><span>${ic("clock", "sm")} ${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span><span>${ic("stetho", "sm")} ${esc(a.doctor_id)}</span><span>${ic("chat", "sm")} ${esc(a.channel)}</span></div>
        <div class="row"><span class="mono faint" style="font-size:11.5px">${esc(a.id)}</span><span class="spacer"></span>${a.status === "booked" ? `<button class="btn sm" data-cancel="${a.id}">${ic("x", "sm")}Cancel</button>` : ""}</div>
      </div></div>`; };
  main.innerHTML = head("Appointments", "Your upcoming visits and history.", `<a class="btn ai-btn" href="#/assistant">${ic("sparkles")}Book with the assistant</a>`) +
    kpis([{ label: "Upcoming", value: up.length, icon: "calendar", tone: "teal" }, { label: "Completed", value: past.filter((a) => a.status === "completed").length, icon: "check", tone: "green" },
      { label: "Cancelled / missed", value: past.filter((a) => ["cancelled", "no_show"].includes(a.status)).length, icon: "x", tone: "amber" }]) +
    `<div class="section-title"><h3>Upcoming</h3><span class="count-pill">${up.length}</span></div>${up.length ? `<div class="stubs">${up.map((a) => stub(a)).join("")}</div>` : empty("No upcoming appointments. Ask the assistant to book one.", "calendar")}
     <div class="section-title"><h3>History</h3><span class="count-pill">${past.length}</span></div>${past.length ? `<div class="stubs">${past.map((a) => stub(a, true)).join("")}</div>` : empty("Nothing yet.", "clock")}`;
  $$("[data-cancel]").forEach((b) => (b.onclick = () => run(b, async () => {
    if (!confirm("Cancel this appointment?")) return;
    await POST(`/appointment/appointments/${b.dataset.cancel}/cancel`, { reason: "patient request" });
    toast("Appointment cancelled. The slot was offered to the waitlist."); route();
  })));
}

async function viewMyResults(main) {
  const rows = await GET(`/lab/patients/${S.user.patient_id}/results`);
  main.innerHTML = head("Test results", "Results appear here after your doctor has reviewed them.") + (rows.length ? `<div class="stack">${rows.map((o) => o.status === "pending_review" ? `
    <div class="card flat"><div class="row">${ic("clock")}<b>${esc((o.tests || []).map((t) => t.name || t).join(", "))}</b><span class="spacer"></span>${chip("Awaiting doctor review", "brass")}</div>
      <div class="muted" style="margin-top:4px">Your doctor will release these results with an explanation once reviewed.</div></div>` : `
    <div class="card"><div class="row"><span class="av sq" style="--h:170">${ic("flask")}</span><h3>${esc(o.results.map((r) => r.name).join(", "))}</h3><span class="spacer"></span><span class="mono faint">${esc(o.id)}</span></div>
      <table class="t" style="margin:12px 0"><thead><tr><th>Test</th><th class="num">Result</th><th>Usual range</th><th>Flag</th></tr></thead><tbody>
      ${o.results.map((r) => `<tr><td><b>${esc(r.name)}</b></td><td class="num"><b>${esc(r.value)}</b> ${esc(r.unit)}</td><td class="faint">${r.ref ? `${r.ref[0]}–${r.ref[1]}` : ""}</td><td>${r.flag === "normal" ? chip("Within range", "ok") : chip(title(r.flag), r.flag.startsWith("critical") ? "bad" : "warn")}</td></tr>`).join("")}</tbody></table>
      <div class="banner ai"><span class="big">${ic("sparkles")}</span><div>${esc(o.explanation.text)}<div style="margin-top:6px">${aiLabel("AI-drafted · reviewed and released by your doctor")}</div></div></div></div>`).join("")}</div>` : empty("No results yet.", "flask"));
}

async function downloadPdf(btn, inv) {
  await run(btn, async () => {
    const r = await api("GET", `/billing/invoices/${inv}/pdf`, undefined, { raw: true });
    const url = URL.createObjectURL(await r.blob());
    const a = Object.assign(document.createElement("a"), { href: url, download: `${inv}.pdf` }); a.click(); setTimeout(() => URL.revokeObjectURL(url), 2000);
  });
}
async function explainBill(btn, iid, host) {
  await run(btn, async () => {
    host.innerHTML = `<div class="banner ai"><span class="big"><span class="typing"><i></i><i></i><i></i></span></span><div class="muted">Asking the billing assistant…</div></div>`;
    const r = await POST("/agents/tasks/explain_bill", { invoice_id: iid });
    host.innerHTML = `<div class="banner ai"><span class="big">${ic("sparkles")}</span><div><div class="pre">${esc(r.text)}</div><div style="margin-top:8px" class="row">${aiLabel()}${r.reconciled ? chip("Totals reconciled with invoice", "ok") : chip("Reconciliation failed", "bad")}</div></div></div>`;
  });
}
async function viewMyBills(main) {
  const inv = await GET("/billing/invoices");
  const due = inv.reduce((s, i) => s + Number(i.balance || 0), 0);
  main.innerHTML = head("Bills", "Every charge explained in plain language, on request.") +
    kpis([{ label: "Outstanding balance", value: money(due), icon: "rupee", tone: due ? "amber" : "green" }, { label: "Invoices", value: inv.length, icon: "receipt", tone: "teal" },
      { label: "Paid in full", value: inv.filter((i) => i.status === "paid").length, icon: "check", tone: "green" }]) +
    (inv.length ? `<div class="stack">${inv.map((i) => `
    <div class="card"><div class="row"><span class="av sq" style="--h:${hue(i.id)}">${ic("receipt")}</span><div><h3>${esc(i.id)}</h3><div class="faint" style="font-size:12px">${when(i.created_at)}</div></div>${chip(i.type.toUpperCase(), "outline")}${st(i.status)}<span class="spacer"></span><div style="text-align:right"><div class="stat"><span class="v">${money(i.total)}</span><span class="l">balance <b>${money(i.balance)}</b> · paid ${money(i.paid)}</span></div></div></div>
      <div class="row" style="margin-top:14px"><button class="btn ai-btn" data-explain="${i.id}">${ic("sparkles")}Explain this bill</button><button class="btn" data-pdf="${i.id}">${ic("download")}Download PDF</button></div>
      <div data-out="${i.id}" style="margin-top:12px"></div></div>`).join("")}</div>` : empty("No bills.", "receipt"));
  $$("[data-explain]").forEach((b) => (b.onclick = () => explainBill(b, b.dataset.explain, $(`[data-out="${b.dataset.explain}"]`))));
  $$("[data-pdf]").forEach((b) => (b.onclick = () => downloadPdf(b, b.dataset.pdf)));
}

async function viewInbox(main) {
  const rows = await GET("/notification/inbox");
  main.innerHTML = head("Inbox", "Messages CityCare has sent you (mock SMS / e-mail provider).") + (rows.length ? `<div class="card pad0"><table class="t"><thead><tr><th style="padding-left:18px">Message</th><th>Channel</th><th>When</th><th>Status</th></tr></thead><tbody>
    ${rows.map((n) => `<tr><td style="padding-left:18px"><div class="row nowrap" style="align-items:flex-start"><span class="av sm sq" style="--h:${n.priority === "high" ? 0 : 170}">${ic(n.channel === "email" ? "mail" : "chat")}</span><div>${esc(n.text)}<div class="faint mono" style="font-size:11px;margin-top:2px">${esc(n.template)} · ${esc(n.ref || "")}</div></div></div></td><td>${chip(n.channel, "outline")}${n.priority === "high" ? " " + chip("urgent", "bad") : ""}</td><td class="faint" style="white-space:nowrap">${when(n.sent_at || n.due_at)}</td><td>${st(n.status)}</td></tr>`).join("")}</tbody></table></div>` : empty("No messages.", "mail"));
}

async function viewPreferences(main) {
  const p = await GET("/agents/memory/preferences");
  main.innerHTML = head("Preferences", "The assistant remembers only non-clinical preferences, and only if you allow it.") + `
    <div class="card" style="max-width:620px"><form class="form" id="pf">
      <label class="check wide"><input type="checkbox" name="consent" ${p.consent ? "checked" : ""}> Allow the assistant to remember my preferences</label>
      <label class="f">Language<select class="i" name="language">${["", "English", "Hindi", "Tamil", "Bengali"].map((l) => `<option ${p.language === l ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <label class="f">Reminder channel<select class="i" name="reminder_channel">${["", "sms", "email"].map((l) => `<option ${p.reminder_channel === l ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <div class="wide row end"><button class="btn primary">${ic("tick")}Save</button></div></form>
      <hr class="rule"><div class="faint row nowrap" style="align-items:flex-start">${ic("lock", "sm")}<span>Unticking the box deletes what was stored. Clinical information is never kept in assistant memory.</span></div></div>`;
  $("#pf").onsubmit = (e) => { e.preventDefault(); const f = new FormData(e.target); run(e.submitter, async () => {
    const r = await PUT("/agents/memory/preferences", { consent: !!f.get("consent"), language: f.get("language") || null, reminder_channel: f.get("reminder_channel") || null });
    toast(r.stored ? "Preferences saved." : "Preferences removed.");
  }); };
}

/* ================================================================== RECEPTION */
let DEPTS = null;
const depts = async () => (DEPTS ||= await GET("/doctor-staff/departments"));
const deptOptions = (sel = "") => DEPTS.map((d) => `<option value="${d.id}" ${d.id === sel ? "selected" : ""}>${esc(d.name)}</option>`).join("");
async function viewFrontDesk(main) {
  await depts();
  main.innerHTML = head("Front desk", `Today, ${new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}`,
    `<button class="btn" id="reg">${ic("user")}Register patient</button><button class="btn primary" id="walk">${ic("plus")}Walk-in</button>`) + `<div id="fdk"></div>
    <div class="grid g-side"><div class="card"><h3>${ic("calendar")} Today's appointments <span class="right" id="cnt"></span></h3><div class="scroll" id="today"></div></div>
      <div class="stack"><div class="card"><h3>${ic("search")} Find a patient</h3><form class="row nowrap" id="sf"><input class="i" name="q" placeholder="Name, phone or ID" style="flex:1"><button class="btn">Search</button></form><div id="sr" style="margin-top:10px"></div></div>
        <div class="card"><h3>${ic("plus")} Book for a patient</h3><form class="form" id="bf"><label class="f">Patient ID<input class="i" name="pid" required placeholder="P-1001"></label>
          <label class="f">Department<select class="i" name="dep">${deptOptions()}</select></label><label class="f">Date<input class="i" type="date" name="date" value="${tomorrow()}"></label>
          <div class="wide row end"><button class="btn">Find slots</button></div></form><div id="slots"></div></div></div></div>`;
  async function load() {
    const r = await GET(`/appointment/appointments?date=${today()}`);
    const items = (r.items || r).sort((a, b) => a.start.localeCompare(b.start));
    $("#cnt").textContent = `${items.length} total`;
    const n = (s) => items.filter((a) => a.status === s).length;
    $("#fdk").innerHTML = kpis([{ label: "Booked today", value: items.length, icon: "calendar", tone: "teal" }, { label: "Waiting to check in", value: n("booked"), icon: "clock", tone: "amber" },
      { label: "Checked in / with doctor", value: n("checked_in") + n("in_consultation"), icon: "stetho", tone: "violet" }, { label: "Completed", value: n("completed"), icon: "check", tone: "green", ring: items.length ? n("completed") / items.length : 0 }]);
    $("#today").innerHTML = items.length ? `<table class="t"><thead><tr><th>Time</th><th>Patient</th><th>Department</th><th>Status</th><th></th></tr></thead><tbody>${items.map((a) => `
      <tr><td><b class="mono">${a.start.slice(11, 16)}</b></td><td>${pid(a.patient_id)}${a.walk_in ? " " + chip("walk-in", "brass") : ""}</td><td>${esc(title(a.department))}<div class="faint">${esc(a.doctor_id || "")}</div></td><td>${st(a.status)}</td>
      <td class="row end">${a.status === "booked" ? `<button class="btn sm primary" data-ci="${a.id}">${ic("tick", "sm")}Check in</button><button class="btn sm ghost" data-ns="${a.id}">No-show</button>` : ""}</td></tr>`).join("")}</tbody></table>` : empty("No appointments today yet.");
    $$("[data-ci]").forEach((b) => (b.onclick = () => run(b, async () => { await POST(`/appointment/appointments/${b.dataset.ci}/checkin`); toast("Checked in — the EMR opens the encounter automatically."); load(); })));
    $$("[data-ns]").forEach((b) => (b.onclick = () => run(b, async () => { await POST(`/appointment/appointments/${b.dataset.ns}/noshow`); load(); })));
  }
  load(); every(10000, load);
  $("#sf").onsubmit = (e) => { e.preventDefault(); run(null, async () => {
    const r = await GET(`/patient/patients?q=${encodeURIComponent(new FormData(e.target).get("q"))}`);
    const items = r.items || r;
    $("#sr").innerHTML = items.length ? `<table class="t"><tbody>${items.slice(0, 8).map((p) => `<tr><td>${avatar(p.first_name + " " + p.last_name, "sm", p.id)}</td><td><b>${esc(p.first_name)} ${esc(p.last_name)}</b> <span class="mono faint">${p.id}</span><div class="faint">${esc(p.dob)} · ${esc(p.phone || "")}</div></td><td>${(p.allergies || []).map((a) => chip(a, "bad")).join(" ")}</td></tr>`).join("")}</tbody></table>` : empty("No match.");
  }); };
  $("#bf").onsubmit = (e) => { e.preventDefault(); const f = new FormData(e.target); run(null, async () => {
    const slots = await GET(`/appointment/slots?department=${f.get("dep")}&date=${f.get("date")}`);
    $("#slots").innerHTML = slots.length ? `<div class="quick" style="margin-top:10px">${slots.slice(0, 18).map((s) => `<button data-slot="${esc(s.slot_id)}">${s.start.slice(11, 16)} · ${esc(s.doctor_name)}</button>`).join("")}</div>` : empty("No free slots that day.");
    $$("[data-slot]").forEach((b) => (b.onclick = () => run(b, async () => {
      const a = await POST("/appointment/appointments", { patient_id: f.get("pid").trim().toUpperCase(), slot_id: b.dataset.slot, channel: "reception" });
      toast(`Booked ${a.id}. Confirmation sent.`); b.remove(); load();
    })));
  }); };
  $("#reg").onclick = () => modal(`<h2>Register a patient</h2><p class="muted">Duplicate checks run on name + date of birth + phone.</p>
    <form class="form" id="rf"><label class="f">First name<input class="i" name="first_name" required></label><label class="f">Last name<input class="i" name="last_name" required></label>
    <label class="f">Date of birth<input class="i" type="date" name="dob" required></label><label class="f">Sex<select class="i" name="sex"><option>F</option><option>M</option><option>O</option></select></label>
    <label class="f">Phone<input class="i" name="phone" required placeholder="+91-9xxxx-xxxxx"></label><label class="f">E-mail<input class="i" name="email" type="email"></label>
    <label class="f wide">Allergies (comma separated)<input class="i" name="allergies" placeholder="penicillin, sulfonamide"></label>
    <label class="f wide" style="flex-direction:row;gap:8px;align-items:center"><input type="checkbox" name="consent" checked> Consent recorded: treatment, data processing and reminders</label>
    <div class="wide row end"><button type="button" class="btn ghost" data-close>Cancel</button><button class="btn primary">Register</button></div></form>`, (m, close) => {
    $("#rf", m).onsubmit = (e) => { e.preventDefault(); const f = new FormData(e.target); run(e.submitter, async () => {
      const c = !!f.get("consent");
      const p = await POST("/patient/patients", { first_name: f.get("first_name"), last_name: f.get("last_name"), dob: f.get("dob"), sex: f.get("sex"), phone: f.get("phone"),
        email: f.get("email") || null, allergies: f.get("allergies").split(",").map((x) => x.trim()).filter(Boolean), consent: { treatment: c, data_processing: c, reminders: c } });
      close(); toast(`Registered ${p.id}`); });
    };
  });
  $("#walk").onclick = () => modal(`<h2>Walk-in</h2><form class="form" id="wf"><label class="f">Patient ID<input class="i" name="pid" required placeholder="P-1001"></label>
    <label class="f">Department<select class="i" name="dep">${deptOptions("general_medicine")}</select></label><label class="f">Doctor (optional)<input class="i" name="doc" placeholder="D-01"></label>
    <div class="wide row end"><button type="button" class="btn ghost" data-close>Cancel</button><button class="btn primary">Check in walk-in</button></div></form>`, (m, close) => {
    $("#wf", m).onsubmit = (e) => { e.preventDefault(); const f = new FormData(e.target); run(e.submitter, async () => {
      const a = await POST("/appointment/walkins", { patient_id: f.get("pid").trim().toUpperCase(), department: f.get("dep"), doctor_id: f.get("doc") || null });
      close(); toast(`Walk-in ${a.id} checked in.`); load(); });
    };
  });
}

/* ================================================================== NURSE */
async function viewTriage(main) {
  main.innerHTML = head("Triage intake", "The assistant suggests an urgency level and department. Red-flag symptoms always escalate to a person, immediately.") + `
    <div class="grid g-side"><div class="card"><h3>${ic("clipboard")} Intake</h3><form class="form" id="tf">
      <label class="f wide">Symptoms (as described)<textarea class="i" name="symptoms" required placeholder="e.g. fever and cough for two days, feels tired"></textarea></label>
      <label class="f">Age<input class="i" type="number" name="age" min="0" max="120" value="40"></label><label class="f">Pain (0–10)<input class="i" type="number" name="pain" min="0" max="10"></label>
      <label class="f">BP systolic<input class="i" type="number" name="bp_sys"></label><label class="f">Heart rate<input class="i" type="number" name="hr"></label>
      <label class="f">SpO₂ %<input class="i" type="number" name="spo2"></label><label class="f">Temp °C<input class="i" type="number" step="0.1" name="temp_c"></label>
      <label class="f">Resp. rate<input class="i" type="number" name="rr"></label><label class="f">Encounter (optional)<input class="i" name="encounter_id" placeholder="E-…"></label>
      <label class="check wide"><input type="checkbox" name="save"> Save suggestion to the encounter as a triage note</label>
      <div class="wide row end"><button class="btn ai-btn lg">${ic("sparkles")}Assess with the Triage Agent</button></div></form>
      <div class="quick" id="ex">${["crushing chest pain radiating to left arm, sweating", "itchy rash on both arms for 3 days", "child with high fever and stiff neck", "twisted ankle playing football, can walk"].map((s) => `<button>${ic("activity", "sm")}${s}</button>`).join("")}</div></div>
      <div id="tout">${empty("The suggestion will appear here, with the protocol it came from.", "sparkles")}</div></div>`;
  $$("#ex button").forEach((b) => (b.onclick = () => { $("[name=symptoms]").value = b.textContent.trim(); }));
  $("#tf").onsubmit = (e) => { e.preventDefault(); const f = Object.fromEntries(new FormData(e.target)); run(e.submitter, async () => {
    const vitals = {}; for (const k of ["bp_sys", "hr", "spo2", "temp_c", "rr"]) if (f[k]) vitals[k] = Number(f[k]);
    const r = await POST("/agents/tasks/triage", { symptoms: f.symptoms, age: Number(f.age) || null, pain: f.pain ? Number(f.pain) : null, vitals, encounter_id: f.encounter_id || null, save: !!f.save });
    $("#tout").innerHTML = r.red_flag ? `<div class="banner red"><span class="big">${ic("alert")}</span><div><b style="font-size:15px">RED FLAG: escalated to a human now</b><div>${esc(r.text)}</div>
        <div style="margin-top:6px">${(r.red_flags || []).map((x) => chip(x, "bad")).join(" ")} ${r.nurse_notified ? chip("Charge nurse paged", "ok") : ""}</div></div></div>`
      : r.status === "blocked" || r.status === "failed" ? `<div class="banner red"><div>${esc(r.text)}</div></div>`
      : `<div class="card ai"><div class="row">${aiLabel()}<span class="spacer"></span>${chip("Level " + r.urgency_level, r.urgency_level <= 2 ? "bad" : r.urgency_level === 3 ? "warn" : "ok")}</div>
        <div class="row nowrap" style="margin:12px 0 4px;gap:14px"><div class="kpi-tile tone-${r.urgency_level <= 2 ? "red" : r.urgency_level === 3 ? "amber" : "green"}" style="padding:0;border:0;box-shadow:none;background:none">${ring((6 - r.urgency_level) / 5, { size: 64, stroke: 6, label: "L" + r.urgency_level })}</div>
        <div><h2>${esc(r.urgency)}</h2><div class="muted">Suggested department: <b>${esc(title(r.department))}</b></div></div></div>
        <hr class="rule"><div class="eyebrow">Why</div><ul style="margin:6px 0;padding-left:18px">${(r.reasons || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
        ${sources(r.sources)}<div class="faint" style="margin-top:8px;font-size:12px">${esc(r.disclaimer || "")}</div>${r.saved_to_encounter ? `<div style="margin-top:8px">${chip("Saved to " + r.saved_to_encounter, "ok")}</div>` : ""}</div>`;
  }); };
}

async function viewBeds(main) {
  main.innerHTML = head("Bed board", "Click a free bed to admit; an occupied bed to transfer or discharge.") + `<div id="wards"></div>`;
  async function load() {
    const wards = await GET("/bed-ward/wards");
    const tot = wards.reduce((s, w) => s + w.beds, 0), occ = wards.reduce((s, w) => s + w.occupied, 0);
    $("#wards").innerHTML = kpis([{ label: "Occupancy", value: Math.round((occ / tot) * 100) + "%", icon: "bed", tone: occ / tot > .85 ? "red" : "teal", sub: `${occ} of ${tot} beds` },
      ...wards.slice(0, 4).map((w) => ({ label: w.name, value: Math.round(w.ratio * 100) + "%", icon: "layers", tone: w.ratio > .85 ? "red" : w.ratio > .7 ? "amber" : "green", sub: `${w.occupied} of ${w.beds} beds` }))]) +
      `<div class="legend-dots" style="margin:-4px 0 14px"><span><i style="background:var(--ok)"></i>Free</span><span><i style="background:var(--accent)"></i>Occupied</span><span><i style="background:var(--warn)"></i>Cleaning</span><span><i style="background:var(--ink-3)"></i>Maintenance</span></div>` +
      wards.map((w) => `<div class="card ward"><h3>${ic("bed")} ${esc(w.name)} <span class="chip outline">${w.occupied}/${w.beds}</span><span class="right">${money(w.daily_rate)}/day</span></h3><div class="meter ${w.ratio > .85 ? "hot" : ""}" style="margin:-2px 0 14px"><i style="width:${w.ratio * 100}%"></i></div><div class="beds">${w.beds_detail.map((b) => `
        <div class="bed ${b.status}" data-bed='${esc(JSON.stringify({ ...b, ward: w.id }))}'><div class="b-top"><b>${esc(b.id)}</b><span class="b-ico">${ic(b.status === "occupied" ? "user" : "bed", "sm")}</span></div><span class="st">${b.status === "free" ? "Free" : b.status === "occupied" ? esc(b.patient_id) : b.status === "cleaning" ? "Cleaning" : title(b.status)}</span></div>`).join("")}</div></div>`).join("");
    $$("[data-bed]").forEach((el) => (el.onclick = () => bedAction(JSON.parse(el.dataset.bed), load)));
  }
  await load(); every(8000, load);
}
function bedAction(b, reload) {
  if (b.status === "free") return modal(`<h2>Admit to ${esc(b.id)}</h2><form class="form" id="af"><label class="f">Patient ID<input class="i" name="patient_id" required placeholder="P-1001"></label>
    <label class="f">Doctor<input class="i" name="doctor_id" value="D-01"></label><label class="f">Department<input class="i" name="department" value="general_medicine"></label>
    <label class="f wide">Reason<input class="i" name="reason" maxlength="200"></label><div class="wide row end"><button type="button" class="btn ghost" data-close>Cancel</button><button class="btn primary">Admit</button></div></form>`, (m, close) => {
    $("#af", m).onsubmit = (e) => { e.preventDefault(); const f = Object.fromEntries(new FormData(e.target)); run(e.submitter, async () => {
      const a = await POST("/bed-ward/admissions", { ...f, patient_id: f.patient_id.trim().toUpperCase(), bed_id: b.id }); close(); toast(`Admitted · ${a.id}. EMR opened an inpatient encounter.`); reload(); }); };
  });
  if (b.status === "cleaning" || b.status === "maintenance") return run(null, async () => { await PUT(`/bed-ward/beds/${b.id}`, { status: "free" }); toast(`${b.id} marked free`); reload(); });
  if (b.status === "occupied") modal(`<h2>${esc(b.id)} · ${esc(b.patient_id)}</h2><p class="muted mono">${esc(b.admission_id)} · since ${when(b.since)}</p>
    <div class="row"><input class="i" id="to" placeholder="Transfer to bed, e.g. GEN-B-04" style="flex:1"><button class="btn" id="tr">Transfer</button></div><hr class="rule">
    <div class="row end"><button class="btn ghost" data-close>Close</button><button class="btn" id="cx">Cancel admission</button><button class="btn primary" id="dc">Discharge</button></div>`, (m, close) => {
    $("#tr", m).onclick = (e) => run(e.target, async () => { await POST(`/bed-ward/admissions/${b.admission_id}/transfer`, { to_bed_id: $("#to", m).value.trim().toUpperCase() }); close(); reload(); });
    $("#dc", m).onclick = (e) => run(e.target, async () => { const r = await POST(`/bed-ward/admissions/${b.admission_id}/discharge`, { reason: "discharged" }); close(); toast(`Discharged after ${r.days} day(s). Billing is building the invoice.`); reload(); });
    $("#cx", m).onclick = (e) => run(e.target, async () => { await POST(`/bed-ward/admissions/${b.admission_id}/discharge`, { reason: "cancelled" }); close(); toast("Admission cancelled (compensating action)."); reload(); });
  });
}

async function viewNurseEncounters(main) {
  const rows = await GET("/emr/encounters?status=open");
  main.innerHTML = head("Open encounters", "Record observations for checked-in and admitted patients.") + kpis([{ label: "Open encounters", value: rows.length, icon: "clipboard" }, { label: "Inpatient", value: rows.filter((e) => e.kind === "ipd").length, icon: "bed", tone: "violet" }, { label: "Outpatient", value: rows.filter((e) => e.kind !== "ipd").length, icon: "stetho", tone: "blue" }]) + (rows.length ? `<div class="card"><table class="t"><thead><tr><th>Encounter</th><th>Patient</th><th>Type</th><th>Department</th><th>Opened</th><th></th></tr></thead><tbody>
    ${rows.map((e) => `<tr><td class="mono">${e.id}</td><td>${pid(e.patient_id)}</td><td>${chip(e.kind.toUpperCase(), "outline")}</td><td>${esc(title(e.department))}</td><td class="faint">${ago(e.opened_at)}</td><td class="row end"><button class="btn sm" data-v="${e.id}">${ic("heart", "sm")}Record vitals</button></td></tr>`).join("")}</tbody></table></div>` : empty("No open encounters."));
  $$("[data-v]").forEach((b) => (b.onclick = () => vitalsModal(b.dataset.v)));
}
function vitalsModal(eid, after) {
  modal(`<h2>Vitals · ${esc(eid)}</h2><form class="form" id="vf">${[["bp_sys", "BP sys"], ["bp_dia", "BP dia"], ["hr", "HR"], ["rr", "RR"], ["temp_c", "Temp °C"], ["spo2", "SpO₂"], ["pain", "Pain"]].map(([k, l]) => `<label class="f">${l}<input class="i" type="number" step="${k === "temp_c" ? 0.1 : 1}" name="${k}"></label>`).join("")}
    <div class="wide row end"><button type="button" class="btn ghost" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`, (m, close) => {
    $("#vf", m).onsubmit = (e) => { e.preventDefault(); const v = {}; for (const [k, x] of new FormData(e.target)) if (x !== "") v[k] = Number(x); run(e.submitter, async () => { await POST(`/emr/encounters/${eid}/vitals`, v); close(); toast("Vitals recorded."); after?.(); }); };
  });
}

/* ================================================================== DOCTOR */
async function viewWorklist(main, [eid]) {
  if (eid) return viewEncounter(main, eid);
  const rows = await GET("/emr/encounters?mine=true&status=open");
  const reds = rows.filter((e) => e.triage?.red_flag).length;
  main.innerHTML = head("Worklist", "Your open encounters. Checked-in patients appear automatically.", `<button class="btn primary" id="newenc">${ic("plus")}New encounter</button>`) +
    kpis([{ label: "Open encounters", value: rows.length, icon: "clipboard", tone: "teal" }, { label: "Red flags", value: reds, icon: "alert", tone: reds ? "red" : "green" },
      { label: "AI-triaged", value: rows.filter((e) => e.triage).length, icon: "sparkles", tone: "violet" }, { label: "Inpatients", value: rows.filter((e) => e.kind === "ipd").length, icon: "bed", tone: "blue" }]) +
    (rows.length ? `<div class="card pad0"><table class="t"><thead><tr><th style="padding-left:18px">Patient</th><th>Type</th><th>Complaint</th><th>Triage</th><th>Opened</th><th></th></tr></thead><tbody>${rows.map((e) => `
      <tr class="click" data-e="${e.id}"><td style="padding-left:18px">${pid(e.patient_id)} <span class="faint mono" style="font-size:11px;margin-left:6px">${e.id}</span></td><td>${chip(e.kind.toUpperCase(), "outline")}</td><td>${e.complaint ? esc(e.complaint) : `<span class="faint">Not recorded yet</span>`}</td><td>${e.triage ? chip(e.triage.urgency?.split(" - ")[0] || "triaged", e.triage.red_flag ? "bad" : "ai") : `<span class="faint">–</span>`}</td><td class="faint">${ago(e.opened_at)}</td><td class="faint">${ic("chevron")}</td></tr>`).join("")}</tbody></table></div>` : empty("No open encounters. Enjoy the quiet.", "check"));
  $$("[data-e]").forEach((r) => (r.onclick = () => (location.hash = `#/worklist/${r.dataset.e}`)));
  $("#newenc").onclick = () => modal(`<h2>New encounter</h2><form class="form" id="nf"><label class="f">Patient ID<input class="i" name="patient_id" required placeholder="P-1003"></label><label class="f wide">Complaint<input class="i" name="complaint"></label>
    <div class="wide row end"><button type="button" class="btn ghost" data-close>Cancel</button><button class="btn primary">Open</button></div></form>`, (m, close) => {
    $("#nf", m).onsubmit = (e) => { e.preventDefault(); const f = Object.fromEntries(new FormData(e.target)); run(e.submitter, async () => {
      const r = await POST("/emr/encounters", { patient_id: f.patient_id.trim().toUpperCase(), complaint: f.complaint, department: "general_medicine" }); close(); location.hash = `#/worklist/${r.id}`; }); };
  });
}
let TESTS = null, DRUGS = null;
async function viewEncounter(main, eid) {
  const e = await GET(`/emr/encounters/${eid}`);
  TESTS ||= await GET("/lab/tests"); DRUGS ||= await GET("/pharmacy/drugs");
  const v = e.vitals.at(-1);
  const vt = (icon, label, val, unit, abn) => `<div class="vital ${abn ? "abn" : ""}"><div class="vl">${ic(icon, "sm")}${label}</div><div class="vv">${val ?? "–"}${val != null && unit ? `<small>${unit}</small>` : ""}</div></div>`;
  main.innerHTML = head(`Encounter ${e.id}`, `Opened ${ago(e.opened_at)} · ${esc(title(e.department || ""))}`,
    `<a class="btn ghost" href="#/worklist">${ic("back")}Worklist</a><button class="btn ai-btn" id="summ">${ic("sparkles")}Draft summary</button>${e.status === "open" ? `<button class="btn primary" id="close">${ic("tick")}Close encounter</button>` : ""}`) + `
    <div class="card patient-banner">${avatar(e.patient_id, "xl", e.patient_id)}<div class="pb-main"><h2><span class="mono">${esc(e.patient_id)}</span>${chip(e.kind.toUpperCase(), "outline")}${st(e.status)}</h2>
      <div class="pb-meta"><span>${ic("clipboard", "sm")}${esc(e.complaint || "No complaint recorded")}</span>${e.diagnosis?.code ? `<span>${ic("file", "sm")}${esc(e.diagnosis.code)} · ${esc(e.diagnosis.text || "")}</span>` : ""}${e.admission_id ? `<span>${ic("bed", "sm")}${esc(e.admission_id)}</span>` : ""}</div></div>
      <span class="spacer"></span>${(e.allergies || []).length ? `<div class="stack" style="gap:6px;align-items:flex-end"><span class="eyebrow" style="color:var(--alert)">Allergies</span><div class="row">${e.allergies.map((a) => `<span class="allergy-pill">${ic("alert", "sm")}${esc(a)}</span>`).join("")}</div></div>` : chip("No known allergies", "ok")}</div>
    <div class="grid g-side"><div class="card"><div class="sheet-tabs">${[["Notes", "file"], ["Diagnosis", "stetho"], ["Orders", "flask"], ["Prescribe", "pill"]].map(([t, i], n) => `<button data-tab="${t}" class="${n ? "" : "on"}">${ic(i)}${t}</button>`).join("")}</div><div id="tab"></div></div>
      <div class="stack"><div class="card"><h3>${ic("heart")} Latest vitals <span class="right"><button class="btn sm" id="addv">${ic("plus", "sm")}Vitals</button></span></h3>${v ? `<div class="vitals">
          ${vt("activity", "BP", v.bp, "mmHg", v.bp && Number(String(v.bp).split("/")[0]) >= 160)}${vt("heart", "Heart rate", v.hr, "bpm", v.hr > 120 || v.hr < 45)}${vt("drop", "SpO₂", v.spo2, "%", v.spo2 != null && v.spo2 < 92)}
          ${vt("thermo", "Temp", v.temp_c, "°C", v.temp_c >= 38.5)}${vt("lungs", "Resp. rate", v.rr, "/min", v.rr > 24)}${vt("gauge", "Pain", v.pain, "/10", v.pain >= 7)}</div>
          <div class="faint" style="font-size:12px;margin-top:8px">${ic("clock", "sm")} recorded ${ago(v.at)}</div>` : empty("None recorded", "heart")}</div>
        ${e.triage ? `<div class="card ai"><h3>Triage ${aiLabel("AI suggestion")}</h3><div><b>${esc(e.triage.urgency)}</b></div><div class="muted">${esc(title(e.triage.department))}</div></div>` : ""}
        <div class="card"><h3>${ic("layers")} Orders & prescriptions</h3>${e.orders.map((o) => `<div class="timeline-item">${ic("flask", "sm")}<span class="mono">${o.id}</span>${st(o.status)}<span class="faint">${o.tests.map((t) => t.code || t).join(", ")}</span></div>`).join("") || ""}
          ${e.prescriptions.map((p) => `<div class="timeline-item">${ic("pill", "sm")}<span class="mono">${p.id}</span>${st(p.status)}<span class="faint">${p.items.length} item(s)</span></div>`).join("") || ""}${!e.orders.length && !e.prescriptions.length ? '<div class="faint">None yet</div>' : ""}</div>
        ${e.summaries.length ? `<div class="card"><h3>${ic("file")} Summaries</h3>${e.summaries.map((s) => `<div class="timeline-item"><span class="mono">${s.id}</span>${chip(s.kind, "ai")}${st(s.status)}</div>`).join("")}</div>` : ""}</div></div>`;
  const reload = () => viewEncounter(main, eid);
  const tabs = {
    Notes: () => `${e.notes.map((n) => `<div class="note"><div class="n-meta">${avatar(title(n.author_role), "sm", n.author_role)}<b style="color:var(--ink-2)">${esc(title(n.author_role))}</b> · v${n.version} · ${ago(n.at)}</div><div class="pre">${esc(n.text)}</div></div>`).join("") || empty("No notes yet.", "file")}
      <form id="nf" class="stack" style="margin-top:10px"><textarea class="i" name="text" required placeholder="Add a clinical note…"></textarea><div class="row end"><button class="btn primary">Add note</button></div></form>`,
    Diagnosis: () => `<form class="form" id="df"><label class="f wide">Presenting complaint<input class="i" name="complaint" value="${esc(e.complaint || "")}"></label><label class="f">ICD-10 code<input class="i" name="code" value="${esc(e.diagnosis.code || "")}" required></label>
      <label class="f" style="grid-column:span 2">Diagnosis<input class="i" name="text" value="${esc(e.diagnosis.text || "")}" required></label><label class="f wide">Plan<textarea class="i" name="plan">${esc(e.plan || "")}</textarea></label><div class="wide row end"><button class="btn primary">Save diagnosis</button></div></form>`,
    Orders: () => `<form id="of"><div class="grid g3" style="gap:8px">${TESTS.map((t) => `<label class="check"><input type="checkbox" name="t" value="${t.code}"> ${esc(t.name)} <span class="faint mono" style="margin-left:auto">${t.code}</span></label>`).join("")}</div><div class="row end" style="margin-top:12px"><button class="btn primary">Order tests</button></div></form>`,
    Prescribe: () => `<form id="rf"><table class="t"><thead><tr><th>Drug</th><th>Dose mg</th><th>× / day</th><th>Days</th></tr></thead><tbody id="rxrows"></tbody></table>
      <div class="row" style="margin-top:8px"><button type="button" class="btn sm" id="addrx">+ Item</button><span class="spacer"></span><button class="btn primary">Issue prescription</button></div>
      <div class="faint" style="margin-top:8px">The Pharmacy Safety Agent checks interactions, allergies, doses and stock before the pharmacist verifies.</div></form>`,
  };
  const rxRow = () => `<tr><td><select class="i" name="drug">${DRUGS.map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}</select></td><td><input class="i" name="dose" type="number" value="500" min="0"></td><td><input class="i" name="freq" type="number" value="2" min="1" max="6"></td><td><input class="i" name="days" type="number" value="5" min="1" max="90"></td></tr>`;
  function show(t) {
    $$("[data-tab]").forEach((b) => b.classList.toggle("on", b.dataset.tab === t));
    $("#tab").innerHTML = tabs[t]();
    if (t === "Notes") $("#nf").onsubmit = (ev) => { ev.preventDefault(); run(ev.submitter, async () => { await POST(`/emr/encounters/${eid}/notes`, { text: new FormData(ev.target).get("text") }); reload(); }); };
    if (t === "Diagnosis") $("#df").onsubmit = (ev) => { ev.preventDefault(); run(ev.submitter, async () => { await PUT(`/emr/encounters/${eid}/diagnosis`, Object.fromEntries(new FormData(ev.target))); toast("Diagnosis saved."); reload(); }); };
    if (t === "Orders") $("#of").onsubmit = (ev) => { ev.preventDefault(); const tests = new FormData(ev.target).getAll("t"); if (!tests.length) return toast("Pick at least one test", { err: true }); run(ev.submitter, async () => { const o = await POST(`/emr/encounters/${eid}/orders`, { tests }); toast(`Order ${o.id} sent to the lab.`); reload(); }); };
    if (t === "Prescribe") {
      $("#rxrows").innerHTML = rxRow(); $("#addrx").onclick = () => $("#rxrows").insertAdjacentHTML("beforeend", rxRow());
      $("#rf").onsubmit = (ev) => { ev.preventDefault(); const items = $$("#rxrows tr").map((tr) => ({ drug_id: $("[name=drug]", tr).value, dose_mg: Number($("[name=dose]", tr).value), frequency_per_day: Number($("[name=freq]", tr).value), days: Number($("[name=days]", tr).value) }));
        run(ev.submitter, async () => { const r = await POST("/emr/prescriptions", { encounter_id: eid, items }); toast(`Prescription ${r.id} sent to pharmacy.`); reload(); }); };
    }
  }
  $$("[data-tab]").forEach((b) => (b.onclick = () => show(b.dataset.tab)));
  show("Notes");
  $("#addv").onclick = () => vitalsModal(eid, reload);
  $("#close")?.addEventListener("click", (ev) => run(ev.target, async () => { await POST(`/emr/encounters/${eid}/close`); toast("Encounter closed. Charges flow to billing."); reload(); }));
  $("#summ").onclick = (ev) => run(ev.target, async () => {
    const r = await POST("/agents/tasks/summary", e.admission_id ? { admission_id: e.admission_id, kind: "discharge" } : { encounter_id: eid });
    toast(r.awaiting_approval ? "Draft ready — review it in Approvals." : r.text); badgeCounts();
    if (r.awaiting_approval) location.hash = "#/approvals";
  });
}

async function viewCritical(main) {
  async function load() {
    const rows = await GET("/lab/critical");
    const openN = rows.filter((a) => a.status !== "acknowledged").length;
    main.innerHTML = head("Critical results", "Paged automatically by the Lab Results Agent. Target: acknowledge within 15 minutes.") +
      kpis([{ label: "Waiting for you", value: openN, icon: "alert", tone: openN ? "red" : "green" }, { label: "Acknowledged", value: rows.length - openN, icon: "check", tone: "green" }, { label: "Target", value: "15 min", icon: "clock", tone: "amber", sub: "from detection to acknowledgement" }]) + (rows.length ? `<div class="stack">${rows.map((a) => {
      const age = (Date.now() - new Date(a.detected_at)) / 1000, open = a.status !== "acknowledged";
      return `<div class="card" style="${open ? "border-color:color-mix(in srgb,var(--alert) 55%,var(--rule));box-shadow:0 10px 30px -18px var(--alert)" : ""}"><div class="row"><span class="av lg sq" style="${open ? "background:linear-gradient(135deg,#f87171,#dc2626)" : "--h:140"}">${ic(open ? "alert" : "tick")}</span><div><div class="row" style="gap:8px"><h3 style="font-size:17px">${esc(a.name)} <span class="mono">${esc(a.value)} ${esc(a.unit)}</span></h3>${chip(title(a.flag), "bad")}</div><span class="status ${open ? "critical" : "good"}">${open ? "Unacknowledged" : "Acknowledged"}</span></div><span class="spacer"></span>
        ${open ? `<span class="countdown">${Math.floor(age / 60)}:${String(Math.floor(age % 60)).padStart(2, "0")} / 15:00</span><button class="btn danger" data-ack="${a.id}">Acknowledge</button>` : `<span class="faint">ack ${when(a.acknowledged_at)}</span>`}</div>
        <div class="muted mono" style="font-size:12px;margin-top:10px">${a.patient_id} · ${a.order_id} · ${a.id} · detected ${when(a.detected_at)} · paged ${a.notified_at ? when(a.notified_at) : "pending"}</div></div>`; }).join("")}</div>` : empty("No critical results.", "check"));
    $$("[data-ack]").forEach((b) => (b.onclick = () => run(b, async () => { const r = await POST(`/lab/critical/${b.dataset.ack}/ack`); toast(r.within_target ? "Acknowledged within target." : "Acknowledged (late — recorded)."); badgeCounts(); load(); })));
  }
  await load(); every(5000, load);
}

async function viewApprovals(main) {
  const readonly = ["administrator", "sre"].includes(S.user.role);
  async function load() {
    const rows = await GET("/agents/approvals" + (readonly ? "?status=pending,approved,rejected,expired" : ""));
    main.innerHTML = head("Approvals", "AI drafts wait here. Nothing reaches a patient, a record or an insurer until a person approves it.") +
      kpis([{ label: "Waiting for review", value: rows.filter((a) => a.status === "pending").length, icon: "clock", tone: "violet" }, { label: "Approved", value: rows.filter((a) => a.status === "approved").length, icon: "check", tone: "green" },
        { label: "Rejected / expired", value: rows.filter((a) => ["rejected", "expired"].includes(a.status)).length, icon: "x", tone: "amber" }]) + (rows.length ? `<div class="stack">${rows.map((a) => `
      <div class="approval"><header><span class="av sm ai">${ic("sparkles")}</span><div><b>${esc(a.title)}</b><div>${aiLabel(a.agent?.replace(/_/g, " ") + " agent")}</div></div><span class="spacer"></span>${st(a.status)}${a.expires_at && a.status === "pending" ? `<span class="countdown">expires ${when(a.expires_at)}</span>` : ""}</header>
        <div class="body">${a.patient_id ? `<div class="faint mono" style="margin-bottom:6px">${a.patient_id} · ${a.kind} · ${a.id}</div>` : ""}
          ${a.status === "pending" && !readonly && a.kind !== "claim_submission" ? `<textarea class="i" data-text="${a.id}">${esc(a.preview || "")}</textarea><div class="faint" style="font-size:12px;margin-top:4px">You can edit before approving. The approved text is what gets recorded.</div>` : `<div class="pre">${esc(a.preview || "")}</div>`}
          ${sources(a.sources)}
          ${a.status === "pending" && !readonly ? `<div class="row end" style="margin-top:10px"><input class="i" data-reason="${a.id}" placeholder="Reason (required to reject)" style="max-width:300px"><button class="btn" data-dec="rejected" data-id="${a.id}">Reject</button><button class="btn primary" data-dec="approved" data-id="${a.id}">${ic("tick")}Approve${a.kind === "claim_submission" ? " & submit" : a.kind === "lab_explanation" ? " & release to patient" : ""}</button></div>` : ""}
          ${a.result ? `<div class="faint mono" style="font-size:11px;margin-top:6px">${esc(JSON.stringify(a.result).slice(0, 220))}</div>` : ""}</div></div>`).join("")}</div>` : empty("Nothing waiting for you.", "check"));
    $$("[data-dec]").forEach((b) => (b.onclick = () => run(b, async () => {
      const id = b.dataset.id, body = { decision: b.dataset.dec, reason: $(`[data-reason="${id}"]`)?.value || null };
      const t = $(`[data-text="${id}"]`); if (t) body.final_text = t.value;
      const r = await POST(`/agents/approvals/${id}/decision`, body);
      const chain = r.outcome?.chain; toast(`${title(r.status)}.${chain ? " Discharge chain: " + chain.steps.map((s) => s.step).join(" → ") : ""}`); badgeCounts(); load();
    })));
  }
  await load();
}

async function viewAdmissions(main) {
  const rows = await GET("/bed-ward/admissions?status=admitted");
  main.innerHTML = head("Inpatients & discharge", "Start a discharge: the Clinical Documentation Agent drafts the summary for your approval; after approval and bed discharge, billing, claim pre-check and patient messages follow automatically.") +
    kpis([{ label: "Current inpatients", value: rows.length, icon: "bed", tone: "teal" }, { label: "Discharge chain", value: "6 steps", icon: "network", tone: "violet", sub: "summary → approval → bed → invoice → claim → message" }]) +
    (rows.length ? `<div class="card"><table class="t"><thead><tr><th>Admission</th><th>Patient</th><th>Bed</th><th>Since</th><th></th></tr></thead><tbody>${rows.map((a) => `<tr><td class="mono">${a.id}</td><td>${pid(a.patient_id)}</td><td>${chip(a.bed_id, "teal")}</td><td class="faint">${when(a.admitted_at)}</td><td class="row end"><button class="btn sm ai-btn" data-d="${a.id}">${ic("sparkles", "sm")}Start discharge</button></td></tr><tr class="hidden" data-out="${a.id}"><td colspan="5"></td></tr>`).join("")}</tbody></table></div>` : empty("No current inpatients."));
  $$("[data-d]").forEach((b) => (b.onclick = () => run(b, async () => {
    const r = await POST("/agents/workflows/discharge", { admission_id: b.dataset.d });
    const out = $(`[data-out="${b.dataset.d}"]`); out.classList.remove("hidden");
    out.firstElementChild.innerHTML = `<div class="row">${r.steps.map((s) => chip(`${s.step.replace(/_/g, " ")}: ${s.status.replace(/_/g, " ")}`, s.status === "done" || s.status === "sent" ? "ok" : "brass")).join(" → ")}</div>${r.summary_request ? `<div class="faint" style="margin-top:6px">Summary draft sent to Approvals.</div>` : ""}`;
    badgeCounts();
  })));
}

/* ================================================================== LAB */
async function viewLabOrders(main) {
  TESTS ||= await GET("/lab/tests");
  const byCode = Object.fromEntries(TESTS.map((t) => [t.code, t]));
  async function load() {
    const rows = await GET("/lab/orders");
    const open = rows.filter((o) => o.status !== "resulted"), done = rows.filter((o) => o.status === "resulted");
    const crit = done.filter((o) => o.results.some((r) => r.flag.startsWith("critical"))).length;
    main.innerHTML = head("Laboratory", "Orders arrive from the EMR via events. Critical values page the doctor automatically.") +
      kpis([{ label: "Waiting", value: open.length, icon: "clock", tone: open.length ? "amber" : "green" }, { label: "Sample collected", value: open.filter((o) => ["in_progress", "partial"].includes(o.status)).length, icon: "drop", tone: "blue" },
        { label: "Resulted", value: done.length, icon: "check", tone: "green" }, { label: "Critical values", value: crit, icon: "alert", tone: crit ? "red" : "green", sub: "doctor paged automatically" }]) + `
      <div class="section-title"><h3>Waiting</h3><span class="count-pill">${open.length}</span></div>${open.length ? `<div class="stack">${open.map((o) => `<div class="card"><div class="row"><span class="av sq" style="--h:${hue(o.id)}">${ic("flask")}</span><div><b class="mono">${o.id}</b><div class="faint" style="font-size:12px">ordered ${ago(o.ordered_at)} by ${esc(o.doctor_id || "–")}</div></div>${st(o.status)}<span class="spacer"></span>${pid(o.patient_id)}</div>
        <form class="form" data-o="${o.id}" style="margin-top:8px">${o.tests.map((t) => { const r = byCode[t.code] || {}; return `<label class="f">${esc(t.name)} <span class="faint">${r.ref_low ?? ""}–${r.ref_high ?? ""} ${esc(r.unit || "")}</span><input class="i" type="number" step="any" name="${t.code}" required></label>`; }).join("")}
        <div class="wide row end">${["received", "ordered"].includes(o.status) ? `<button type="button" class="btn" data-s="${o.id}">${ic("drop")}Sample collected</button>` : ""}<button class="btn primary">${ic("send")}Release results</button></div></form></div>`).join("")}</div>` : empty("No pending orders.", "check")}
      <div class="section-title"><h3>Recently resulted</h3><span class="count-pill">${done.length}</span></div>${done.length ? `<div class="card pad0"><table class="t"><thead><tr><th style="padding-left:18px">Order</th><th>Patient</th><th>Results</th></tr></thead><tbody>${done.slice(0, 15).map((o) => `<tr><td class="mono" style="padding-left:18px">${o.id}</td><td>${pid(o.patient_id)}</td><td>${o.results.map((r) => `${esc(r.name)} <b>${r.value}</b> ${r.flag !== "normal" ? chip(title(r.flag), r.flag.startsWith("critical") ? "bad" : "warn") : ""}`).join(" · ")}</td></tr>`).join("")}</tbody></table></div>` : ""}`;
    $$("[data-s]").forEach((b) => (b.onclick = () => run(b, async () => { await POST(`/lab/orders/${b.dataset.s}/sample`); load(); })));
    $$("form[data-o]").forEach((f) => (f.onsubmit = (e) => { e.preventDefault(); run(e.submitter, async () => {
      const r = await POST(`/lab/orders/${f.dataset.o}/results`, { results: [...new FormData(f)].map(([test, value]) => ({ test, value: Number(value) })) });
      const crit = r.results.filter((x) => x.flag.startsWith("critical"));
      toast(crit.length ? `CRITICAL value flagged — the doctor is being paged.` : "Results released to the EMR."); load(); }); }));
  }
  await load(); every(10000, () => { if (!document.activeElement || document.activeElement.tagName !== "INPUT") load(); });
}

/* ================================================================== PHARMACY */
async function viewPharmacyQueue(main) {
  async function load() {
    const rows = await GET("/pharmacy/queue");
    const open = rows.filter((q) => !["dispensed", "rejected"].includes(q.status));
    const warned = open.filter((q) => (q.safety_review?.warnings || []).length).length;
    main.innerHTML = head("Verification queue", "The Pharmacy Safety Agent attaches warnings with their source. You decide; overrides need a reason.") +
      kpis([{ label: "To verify", value: open.filter((q) => NEEDS_RX_DECISION.includes(q.status)).length, icon: "clipboard", tone: "amber" }, { label: "With safety warnings", value: warned, icon: "alert", tone: warned ? "red" : "green" },
        { label: "Approved, ready to dispense", value: open.filter((q) => q.status === "approved").length, icon: "package", tone: "teal" }, { label: "Dispensed / closed", value: rows.length - open.length, icon: "check", tone: "green" }]) + (open.length ? `<div class="stack">${open.map((q) => {
      const w = q.safety_review?.warnings || [];
      return `<div class="card"><div class="row"><span class="av sq" style="--h:25">${ic("pill")}</span><div><h3 class="mono">${q.id}</h3><div class="faint mono" style="font-size:11.5px">${q.encounter_id}</div></div>${st(q.status)}${pid(q.patient_id)}<span class="spacer"></span>${q.safety_review ? chip(`${w.length} warning${w.length === 1 ? "" : "s"}`, w.length ? "bad" : "ok") : chip("safety check running…", "ai")}</div>
        <table class="t" style="margin:8px 0"><thead><tr><th>Drug</th><th class="num">Dose</th><th class="num">× / day</th><th class="num">Days</th><th class="num">Qty</th></tr></thead><tbody>${q.items.map((i) => `<tr><td>${esc(i.drug_name || i.drug_id)}</td><td class="num">${i.dose_mg} mg</td><td class="num">${i.frequency_per_day}</td><td class="num">${i.days}</td><td class="num">${i.quantity ?? ""}</td></tr>`).join("")}</tbody></table>
        ${w.map((x) => `<div class="warning-card ${x.severity === "moderate" ? "moderate" : ""}"><div class="row">${chip(x.severity, x.severity === "moderate" ? "warn" : "bad")}${chip(x.type)}${aiLabel("Pharmacy Safety Agent")}</div><div style="margin-top:4px">${esc(x.message)}</div><div class="src">${esc(x.source)}</div></div>`).join("")}
        ${q.safety_review ? `<div class="faint" style="font-size:12px">Checked: ${(q.safety_review.checked || []).join(", ")}</div>` : ""}
        <div class="row end" style="margin-top:10px">${NEEDS_RX_DECISION.includes(q.status) ? `<input class="i" data-r="${q.id}" placeholder="Reason (required for override / reject)" style="max-width:320px">
          ${w.length ? `<button class="btn" data-d="override" data-id="${q.id}">Override</button>` : `<button class="btn primary" data-d="approve" data-id="${q.id}">Approve</button>`}<button class="btn" data-d="reject" data-id="${q.id}">Reject</button><button class="btn ghost" data-chk="${q.id}">${ic("sparkles", "sm")}Re-check</button>`
          : `<button class="btn primary" data-disp="${q.id}">${ic("package")}Dispense</button>`}</div></div>`; }).join("")}</div>` : empty("Queue is clear.", "check"));
    $$("[data-d]").forEach((b) => (b.onclick = () => run(b, async () => { await POST(`/pharmacy/prescriptions/${b.dataset.id}/decision`, { decision: b.dataset.d, reason: $(`[data-r="${b.dataset.id}"]`).value || null }); toast(`Decision recorded: ${b.dataset.d}.`); badgeCounts(); load(); })));
    $$("[data-disp]").forEach((b) => (b.onclick = () => run(b, async () => { const d = await POST("/pharmacy/dispense", { prescription_id: b.dataset.disp }); toast(`Dispensed ${d.id}. Stock and billing updated.`); badgeCounts(); load(); })));
    $$("[data-chk]").forEach((b) => (b.onclick = () => run(b, async () => { const r = await POST("/agents/tasks/pharmacy_check", { prescription_id: b.dataset.chk }); toast(r.text); load(); })));
  }
  await load(); every(8000, () => { if (document.activeElement?.tagName !== "INPUT") load(); });
}
async function viewStock(main) {
  const rows = await GET("/pharmacy/stock");
  const low = rows.filter((d) => d.below_reorder).length;
  main.innerHTML = head("Stock", "Live stock levels; dispensing decrements them through events.") + kpis([{ label: "Medicines", value: rows.length, icon: "pill" }, { label: "Below reorder level", value: low, icon: "alert", tone: low ? "red" : "green" },
    { label: "Units in stock", value: rows.reduce((s, d) => s + d.stock, 0).toLocaleString(), icon: "package", tone: "blue" }]) + `<div class="grid g-side"><div class="card"><table class="t"><thead><tr><th>Drug</th><th>Category</th><th class="num">In stock</th><th class="num">Reorder at</th><th></th></tr></thead><tbody>${rows.map((d) => `
    <tr><td>${esc(d.name)}<div class="faint mono">${d.id}</div></td><td>${esc(title(d.category))}</td><td class="num"><b>${d.stock}</b></td><td class="num">${d.reorder_level}</td><td class="row end">${d.below_reorder ? chip("below reorder", "bad") : ""}<button class="btn sm" data-rs="${d.id}">${ic("plus", "sm")}Restock</button></td></tr>`).join("")}</tbody></table></div>
    <div class="card"><h3>Stock vs reorder level</h3><div id="sc"></div></div></div>`;
  Charts.bars($("#sc"), rows.slice().sort((a, b) => a.stock / a.reorder_level - b.stock / b.reorder_level).slice(0, 12).map((d) => ({ label: d.name, value: Math.round((d.stock / d.reorder_level) * 100), sub: `${d.stock} / reorder ${d.reorder_level}` })), { unit: "%", target: 100, title: "stock as % of reorder level" });
  $$("[data-rs]").forEach((b) => (b.onclick = () => { const q = prompt("Quantity to add", "200"); if (q) run(b, async () => { await POST(`/pharmacy/stock/${b.dataset.rs}/restock`, { quantity: Number(q) }); route(); }); }));
}

/* ================================================================== BILLING */
async function viewBilling(main) {
  async function load() {
    const inv = await GET("/billing/invoices");
    const due = inv.reduce((s, i) => s + Number(i.balance || 0), 0), billed = inv.reduce((s, i) => s + Number(i.total || 0), 0);
    main.innerHTML = head("Billing & claims", "Invoices are built from charge events; the Billing Agent explains bills and pre-checks claims.", `<form class="row nowrap" id="gf"><input class="i" name="pid" placeholder="Patient ID" style="width:150px" required><button class="btn">${ic("search")}Check charges</button></form>`) +
      kpis([{ label: "Billed", value: money(billed), icon: "receipt", tone: "teal" }, { label: "Outstanding", value: money(due), icon: "rupee", tone: due ? "amber" : "green" },
        { label: "Invoices", value: inv.length, icon: "file", tone: "blue" }, { label: "Collected", value: billed ? Math.round(((billed - due) / billed) * 100) + "%" : "–", icon: "trend", tone: "green", ring: billed ? (billed - due) / billed : 0 }]) + `<div id="charges"></div>
      <div class="card pad0"><div class="card-head">${ic("receipt")}<h3>Invoices</h3><span class="spacer"></span><span class="chip outline">${inv.length}</span></div><table class="t"><thead><tr><th>Invoice</th><th>Patient</th><th>Type</th><th class="num">Total</th><th class="num">Balance</th><th>Status</th><th></th></tr></thead><tbody>${inv.map((i) => `
        <tr><td class="mono"><b>${i.id}</b></td><td>${pid(i.patient_id)}</td><td>${chip(i.type.toUpperCase(), "outline")}</td><td class="num">${money(i.total)}</td><td class="num">${money(i.balance)}</td><td>${st(i.status)}</td>
          <td class="row end"><button class="btn sm" data-x="${i.id}">${ic("sparkles", "sm")}Explain</button><button class="btn sm" data-pc="${i.id}">${ic("shield", "sm")}Claim pre-check</button><button class="btn sm ghost" data-pay="${i.id}" data-bal="${i.balance}">Payment</button><button class="btn sm ghost" data-pdf="${i.id}">PDF</button></td></tr>
        <tr class="hidden" data-out="${i.id}"><td colspan="7"></td></tr>`).join("")}</tbody></table></div>`;
    const out = (id) => { const r = $(`[data-out="${id}"]`); r.classList.remove("hidden"); return r.firstElementChild; };
    $$("[data-x]").forEach((b) => (b.onclick = () => explainBill(b, b.dataset.x, out(b.dataset.x))));
    $$("[data-pdf]").forEach((b) => (b.onclick = () => downloadPdf(b, b.dataset.pdf)));
    $$("[data-pc]").forEach((b) => (b.onclick = () => run(b, async () => {
      const r = await POST("/agents/tasks/precheck_claim", { invoice_id: b.dataset.pc });
      out(b.dataset.pc).innerHTML = `<div class="card ai flat"><div class="row">${aiLabel()}${chip(r.ready ? "Ready to submit" : "Not ready", r.ready ? "ok" : "bad")}${r.awaiting_approval ? chip("Sent to Approvals", "ai") : ""}</div>
        <div style="margin:6px 0">${esc(r.text)}</div>${(r.findings || []).map((f) => `<div class="warning-card ${f.severity === "blocker" ? "" : "moderate"}"><div class="row">${chip(f.severity, f.severity === "blocker" ? "bad" : "warn")}${chip(f.type)}<b>${esc(f.item || "")}</b></div><div>${esc(f.message)}</div><div class="src">${esc(f.source || "")}</div></div>`).join("")}
        <div class="faint">Required documents: ${(r.required_documents || []).map(esc).join(", ")}</div></div>`;
      badgeCounts();
    })));
    $$("[data-pay]").forEach((b) => (b.onclick = () => { const a = prompt("Amount received", b.dataset.bal); if (a) run(b, async () => { await POST(`/billing/invoices/${b.dataset.pay}/payments`, { amount: Number(a), method: "card" }); toast("Payment recorded."); load(); }); }));
    $("#gf").onsubmit = (e) => { e.preventDefault(); const pid = new FormData(e.target).get("pid").trim().toUpperCase(); run(e.submitter, async () => {
      const ch = await GET(`/billing/charges?patient_id=${pid}`);
      $("#charges").innerHTML = `<div class="card" style="margin-bottom:16px"><h3>Unbilled charges · <span class="mono">${pid}</span><span class="right">${money(ch.reduce((s, c) => s + c.amount, 0))}</span></h3>${ch.length ? `<table class="t"><tbody>${ch.map((c) => `<tr><td class="mono">${esc(c.code)}</td><td>${esc(c.description)}</td><td>${chip(c.kind)}</td><td class="num">${money(c.amount)}</td></tr>`).join("")}</tbody></table><div class="row end" style="margin-top:8px"><button class="btn primary" id="geninv">Generate invoice</button></div>` : empty("No unbilled charges.")}</div>`;
      $("#geninv")?.addEventListener("click", (ev) => run(ev.target, async () => { const i = await POST("/billing/invoices", { patient_id: pid }); toast(`Invoice ${i.id} · ${money(i.total)}`); load(); }));
    }); };
  }
  await load();
}
async function viewClaims(main) {
  const rows = await GET("/billing/claims");
  main.innerHTML = head("Claims", "Pre-checked by the Billing & Insurance Agent; submitted only after a billing officer approves.") +
    kpis([{ label: "Claims", value: rows.length, icon: "shield" }, { label: "Needs information", value: rows.filter((c) => c.status === "needs_info").length, icon: "alert", tone: "amber" }, { label: "Submitted", value: rows.filter((c) => c.status === "submitted").length, icon: "send", tone: "green" }]) + (rows.length ? `<div class="card"><table class="t"><thead><tr><th>Claim</th><th>Invoice</th><th>Status</th><th>Findings</th><th>Insurer ref</th></tr></thead><tbody>${rows.map((c) => `<tr><td class="mono">${c.id}</td><td class="mono">${c.invoice_id}</td><td>${st(c.status)}</td><td>${(c.findings || []).map((f) => chip(f.rule || f.type, f.severity === "blocker" ? "bad" : "warn")).join(" ")}</td><td class="mono">${esc(c.insurer_ref || "–")}</td></tr>`).join("")}</tbody></table></div>` : empty("No claims yet. Run a pre-check from Billing."));
}

/* ================================================================== ADMIN */
async function viewOpsBrief(main) {
  main.innerHTML = head("Operations brief", "Advisory only. Every figure links to the query it came from.", `<button class="btn ai-btn" id="gen">${ic("sparkles")}Generate brief</button>`) + `<div id="brief">${empty("Generate a brief to see occupancy, waits, stock and surge warnings.", "sparkles")}</div>`;
  const gen = async (b) => run(b, async () => {
    $("#brief").innerHTML = `<div class="banner ai"><span class="big"><span class="typing"><i></i><i></i><i></i></span></span><div>The Operations Agent is querying occupancy, appointments, stock and metrics…</div></div>`;
    const r = await POST("/agents/tasks/ops_brief", {});
    $("#brief").innerHTML = `${r.surge ? `<div class="banner red" style="margin-bottom:16px"><span class="big">${ic("alert")}</span><div><b>Surge warning</b><div>${esc(r.text)}</div></div></div>` : `<div class="banner ai" style="margin-bottom:16px"><span class="big">${ic("sparkles")}</span><div>${esc(r.text || "")}<div style="margin-top:6px">${aiLabel("Operations Agent · advisory")}</div></div></div>`}
      <div class="grid g-side"><div class="card ai"><h3>Figures ${aiLabel("every figure has its source query")}<span class="right">${r.figures.length} figures</span></h3><div class="figs">${r.figures.map((f) => `<div class="fig" title="${esc(f.source || "")}"><span class="fl">${esc(f.label)}</span><span class="fv">${esc(f.value)}</span><span class="fs">↳ ${esc(f.source || "")}</span></div>`).join("")}</div></div>
      <div class="stack"><div class="card"><h3>${ic("alert")} Warnings</h3>${r.warnings.length ? r.warnings.map((w) => `<div class="warning-card"><div>${esc(w.text)}</div><div class="src">${esc(w.rule)}</div></div>`).join("") : '<div class="faint">No thresholds breached.</div>'}</div>
        <div class="card"><h3>${ic("list")} Playbook recommendations</h3>${r.recommendations.length ? r.recommendations.map((x) => `<div style="margin-bottom:8px">${esc(x.text)}<div class="faint mono" style="font-size:11px">${esc(x.source)}</div></div>`).join("") : '<div class="faint">None needed.</div>'}</div></div></div>`;
  });
  $("#gen").onclick = (e) => gen(e.target);
  gen($("#gen"));
}
async function viewClinicalDash(main) {
  const d = await GET("/ops/dash/3");
  const card = (id, t, sub = "") => `<div class="card"><h3>${t}<span class="right">${sub}</span></h3><div id="${id}"></div></div>`;
  main.innerHTML = head("Clinical operations", "Dashboard 3 · business and clinical KPIs (aggregates only — no patient identifiers).") + `
    ${kpis([{ label: "Prescriptions", value: d.prescriptions ?? 0, icon: "pill", tone: "teal" }, { label: "Invoices", value: Object.values(d.invoices || {}).reduce((a, b) => a + b, 0), icon: "receipt", tone: "blue" },
      { label: "Critical alerts sent", value: d.critical_alerts?.sent || 0, icon: "alert", tone: "red" }, { label: "No-show rate", value: Math.round((d.noshow_rate || 0) * 100) + "%", icon: "calendar", tone: "amber" }])}
    <div class="grid g2">${card("c1", "Bed occupancy by ward", "%")}${card("c2", "Appointments booked by department")}${card("c3", "Lab turnaround p95 by test group", "minutes")}${card("c4", "OPD wait p95 by department", "minutes")}${card("c5", "Bookings by channel")}${card("c6", "Stock alerts")}</div>`;
  Charts.bars($("#c1"), Object.entries(d.bed_occupancy || {}).map(([k, v]) => ({ label: k, value: Math.round(v * 100) })), { unit: "%", max: 100, target: 85, title: "ward" });
  Charts.bars($("#c2"), Object.entries(d.booked_by_department || {}).map(([k, v]) => ({ label: title(k), value: v })), { title: "department" });
  Charts.bars($("#c3"), Object.entries(d.lab_turnaround || {}).map(([k, v]) => ({ label: title(k), value: v.p95 / 60000, sub: `${v.count} results` })), { title: "test group" });
  Charts.bars($("#c4"), Object.entries(d.opd_wait || {}).map(([k, v]) => ({ label: title(k), value: v.p95 / 60000, sub: `${v.count} patients` })), { title: "department" });
  Charts.bars($("#c5"), Object.entries(d.booked_by_channel || {}).map(([k, v]) => ({ label: title(k), value: v })), { title: "channel" });
  Charts.bars($("#c6"), Object.entries(d.stock_low || {}).map(([k, v]) => ({ label: k, value: v })), { title: "drug" });
}
async function viewAgents(main) {
  const [agents, runs] = await Promise.all([GET("/agents/agents"), GET("/agents/runs")]);
  main.innerHTML = head("AI agents", "Discovered live from each agent's A2A card (/.well-known/agent.json).") +
    kpis([{ label: "Agents online", value: `${agents.filter((a) => a.up).length}/${agents.length}`, icon: "bot", tone: "violet", ring: agents.length ? agents.filter((a) => a.up).length / agents.length : 0 },
      { label: "Recent runs", value: runs.length, icon: "activity", tone: "teal" }, { label: "Blocked by guardrails", value: runs.filter((r) => r.status === "blocked").length, icon: "shield", tone: "amber", sub: "the intended outcome" }]) +
    `<div class="grid g3">${agents.map((a) => `
    <div class="card hover agent-card"><div class="ac-top"><span class="av lg ai">${ic("bot")}</span><div><b>${esc(a.name || a.component)}</b><span class="status ${a.up ? "good" : "critical"}">${a.up ? "Online" : "Down"}</span></div></div>
      <div class="muted">${esc(a.description || "")}</div><div class="row">${a.autonomy ? chip(a.autonomy, "ai") : ""}</div><div class="sources" style="margin-top:0">${(a.skills || []).map((s) => chip(s.id)).join("")}</div></div>`).join("")}</div>
    <div class="card" style="margin-top:16px"><h3>${ic("list")} Recent orchestrated runs</h3><table class="t"><thead><tr><th>Run</th><th>Role</th><th>Intent</th><th>Agent</th><th>Status</th><th>When</th></tr></thead><tbody>${runs.slice(0, 30).map((r) => `<tr><td class="mono">${r.id}</td><td>${esc(r.role)}</td><td>${esc(r.intent || "")}</td><td>${esc(r.agent || "–")}</td><td>${st(r.status === "ok" ? "completed" : r.status)}</td><td class="faint">${ago(r.at)}</td></tr>`).join("")}</tbody></table></div>`;
}

/* ------------------------------------------------------------------ role -> workspace */
const VIEWS = {
  patient: [{ id: "assistant", label: "Assistant", ic: "sparkles", render: viewAssistant }, { id: "appointments", label: "Appointments", ic: "calendar", render: viewMyAppointments },
    { id: "results", label: "Results", ic: "flask", render: viewMyResults }, { id: "bills", label: "Bills", ic: "receipt", render: viewMyBills },
    { id: "inbox", label: "Inbox", ic: "inbox", render: viewInbox }, { id: "prefs", label: "Preferences", ic: "sliders", render: viewPreferences }],
  receptionist: [{ id: "desk", label: "Front desk", ic: "desk", render: viewFrontDesk }, { id: "assistant", label: "Assistant", ic: "sparkles", render: viewAssistant }],
  nurse: [{ id: "triage", label: "Triage", ic: "activity", render: viewTriage }, { id: "beds", label: "Bed board", ic: "bed", render: viewBeds },
    { id: "encounters", label: "Encounters", ic: "heart", render: viewNurseEncounters }, { id: "inbox", label: "Inbox", ic: "inbox", render: viewInbox }],
  doctor: [{ id: "worklist", label: "Worklist", ic: "clipboard", render: viewWorklist }, { id: "critical", label: "Critical results", ic: "alert", render: viewCritical },
    { id: "approvals", label: "Approvals", ic: "sparkles", render: viewApprovals }, { id: "inpatients", label: "Inpatients", ic: "bed", render: viewAdmissions },
    { id: "triage", label: "Triage", ic: "activity", render: viewTriage }, { id: "inbox", label: "Inbox", ic: "inbox", render: viewInbox }],
  lab_technician: [{ id: "orders", label: "Lab orders", ic: "flask", render: viewLabOrders }],
  pharmacist: [{ id: "queue", label: "Verification", ic: "pill", render: viewPharmacyQueue }, { id: "stock", label: "Stock", ic: "package", render: viewStock }, { id: "inbox", label: "Inbox", ic: "inbox", render: viewInbox }],
  billing_officer: [{ id: "billing", label: "Billing", ic: "receipt", render: viewBilling }, { id: "approvals", label: "Approvals", ic: "sparkles", render: viewApprovals }, { id: "claims", label: "Claims", ic: "shield", render: viewClaims }],
  administrator: [{ id: "brief", label: "Operations brief", ic: "sparkles", render: viewOpsBrief }, { id: "clinical", label: "Clinical dashboard", ic: "dashboard", render: viewClinicalDash },
    { id: "agents", label: "AI agents", ic: "bot", render: viewAgents }, { id: "approvals", label: "All approvals", ic: "check", render: viewApprovals }],
  sre: [], // filled by sre.js
};

window.addEventListener("DOMContentLoaded", () => (S.user ? renderShell() : renderLogin()));
