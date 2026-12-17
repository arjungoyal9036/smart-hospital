/* Mission control — the SRE "night shift" console. Reads the telemetry collector through the gateway
   (/api/ops/...) - the local stand-in for Application Insights / Azure Monitor workbooks - and the
   supervisor control API (/api/control/...) - the local stand-in for Container Apps revisions. */
"use strict";
const MC = { tab: "overview", traceId: null };
const pctTable = (obj, unit = "ms", label = "") => {
  const rows = Object.entries(obj || {});
  return rows.length ? `<table class="t"><thead><tr><th>${label}</th><th class="num">p50</th><th class="num">p95</th><th class="num">count</th></tr></thead><tbody>${rows.map(([k, v]) =>
    `<tr><td>${esc(k)}</td><td class="num">${Charts.fmt(v.p50, unit === "ms" ? " ms" : unit)}</td><td class="num">${Charts.fmt(v.p95, unit === "ms" ? " ms" : unit)}</td><td class="num">${v.count ?? ""}</td></tr>`).join("")}</tbody></table>` : `<div class="faint">No samples yet.</div>`;
};
const objItems = (o, f = (x) => x) => Object.entries(o || {}).map(([k, v]) => ({ label: k, value: f(v) })).sort((a, b) => b.value - a.value);
const pctStatus = (v, good, warn) => (v <= good ? "good" : v <= warn ? "warning" : "critical");
const sev = (n) => ["", "critical", "serious", "warning", "warning"][n] || "warning";

async function viewMission(main) {
  main.innerHTML = `<div class="page-head"><div class="title"><div class="pg-ico">${ic("dashboard")}</div><div><span class="live-pill"><span class="dot-live"></span>Live · refreshes every 10 s</span><h1 style="margin-top:6px">Mission control</h1>
      <div class="sub">Traces, metrics, logs, alerts and SLOs for the Smart Hospital Platform. Telemetry contains no names, contacts or clinical text.</div></div></div>
      <form class="row nowrap" id="corrf"><input class="i mono" id="corr" placeholder="correlation id  c-…" style="width:230px"><button class="btn primary" id="corrgo">${ic("search")}Trace it</button></form></div>
    <div class="mc-tabs" id="mct">${[["overview", "Overview"], ["d1", "1 · Service health"], ["d2", "2 · Performance"], ["d3", "3 · Clinical"], ["d4", "4 · Events"], ["d5", "5 · AI agents"], ["d6", "6 · Security"],
      ["traces", "Traces"], ["map", "App map"], ["logs", "Logs"], ["alerts", "Alerts"], ["slo", "SLOs"], ["chaos", "Chaos & drills"]].map(([k, l]) => `<button data-t="${k}" class="${k === MC.tab ? "on" : ""}">${l}</button>`).join("")}</div>
    <div id="mc"></div>`;
  $$("#mct button").forEach((b) => (b.onclick = () => { MC.tab = b.dataset.t; $$("#mct button").forEach((x) => x.classList.toggle("on", x === b)); draw(); }));
  $("#corrf").onsubmit = (e) => e.preventDefault();
  $("#corrgo").onclick = () => { const c = $("#corr").value.trim(); if (c) { MC.tab = "logs"; MC.corr = c; $$("#mct button").forEach((x) => x.classList.toggle("on", x.dataset.t === "logs")); draw(); } };
  const draw = () => run(null, () => TABS[MC.tab]($("#mc")));
  await draw();
  every(10000, () => { if (!["traces", "logs", "chaos"].includes(MC.tab) || (MC.tab === "traces" && !MC.traceId)) draw(); });
}

const KPI_ICON = { "Requests · 15 min": "activity", "Failure rate": "alert", "p95 latency": "clock", "Active alerts": "bell", "Agent runs": "bot", "LLM calls": "sparkles", "Guardrail blocks": "shield",
  "Est. cost (USD)": "rupee", "Audit records": "file", "Auth failures": "lock", "After-hours access": "moon", "403 denials": "x", "Published · 60 min": "send", "Consumed · 60 min": "inbox", "Dead-lettered": "alert", "Outbox pending": "layers" };
const kpi = (label, value, status, note = "") => `<div class="card kpi"><div class="row nowrap" style="gap:8px"><span class="av sm sq" style="background:var(--accent-soft);color:var(--accent);box-shadow:none">${ic(KPI_ICON[label] || "activity", "sm")}</span><div class="l">${label}</div></div><div class="v">${value}</div><div class="row" style="margin-top:4px">${status ? `<span class="status ${status}">${{ good: "Healthy", warning: "Watch", serious: "Degraded", critical: "Breach" }[status]}</span>` : ""}<span class="note">${note}</span></div></div>`;

const TABS = {
  async overview(el) {
    const [o, d1, al] = await Promise.all([GET("/ops/overview"), GET("/ops/dash/1"), GET("/ops/alerts")]);
    const active = al.alerts.filter((a) => a.state === "firing");
    el.innerHTML = `<div class="grid g4" style="margin-bottom:16px">
        ${kpi("Requests · 15 min", Charts.fmt(o.requests), null, `${o.traces} traces`)}
        ${kpi("Failure rate", (o.failure_rate * 100).toFixed(2) + "%", pctStatus(o.failure_rate, 0.01, 0.05), "target < 1%")}
        ${kpi("p95 latency", Charts.fmt(o.p95_ms) + " ms", pctStatus(o.p95_ms, 800, 2000), "target < 800 ms")}
        ${kpi("Active alerts", active.length, active.length ? sev(Math.min(...active.map((a) => a.severity))) : "good", al.window_scale !== 1 ? `windows × ${al.window_scale} (demo)` : "")}</div>
      <div class="grid g-side"><div class="card"><h3>Requests per minute by service <span class="right">last 60 min</span></h3><div id="rq"></div></div>
        <div class="card"><h3>Firing alerts</h3>${active.length ? active.map((a) => `<div class="alert-row"><span class="status ${sev(a.severity)}">Sev ${a.severity}</span><div><b>${esc(a.title)}</b><div class="faint">${esc(a.target || "")} · ${esc(a.detail)}</div></div><span class="faint">${ago(new Date(a.fired_at * 1000).toISOString())}</span></div>`).join("") : `<div class="row"><span class="status good">All clear</span></div>`}</div></div>
      <div class="card" style="margin-top:16px"><h3>Replicas <span class="right">${d1.services.filter((s) => s.replicas).length}/${d1.services.length} up</span></h3><div class="svc-grid">${d1.services.map(svcTile).join("")}</div></div>`;
    Charts.line($("#rq"), d1.requests, { unit: "", title: "requests per minute" });
  },
  async d1(el) {
    const d = await GET("/ops/dash/1");
    el.innerHTML = `<div class="grid g2"><div class="card"><h3>Requests per minute</h3><div id="rq"></div></div>
      <div class="card"><h3>Availability tests <span class="right">2 probe locations</span></h3><table class="t"><thead><tr><th>Location</th><th>Test</th><th class="num">Success</th><th class="num">Avg</th></tr></thead><tbody>${d.availability.map((a) => `<tr><td>${esc(a.location)}</td><td>${esc(a.test)}</td><td class="num"><span class="status ${a.ok === a.total ? "good" : "critical"}">${a.ok}/${a.total}</span></td><td class="num">${a.avg_ms} ms</td></tr>`).join("")}</tbody></table></div></div>
      <div class="card" style="margin-top:16px"><h3>Services <span class="right">replicas · restarts · CPU · memory · revision</span></h3><table class="t"><thead><tr><th>Service</th><th>State</th><th class="num">Req/min</th><th class="num">Failures</th><th class="num">p95</th><th class="num">Restarts</th><th class="num">CPU</th><th class="num">Mem</th><th>Revision</th></tr></thead><tbody>${d.services.map((s) => `
        <tr><td class="mono">${esc(s.service)}</td><td><span class="status ${s.replicas ? "good" : "critical"}">${s.replicas ? "Running" : "Down"}</span></td><td class="num">${s.req_per_min}</td><td class="num">${(s.failure_rate * 100).toFixed(1)}%</td><td class="num">${Charts.fmt(s.p95_ms)} ms</td><td class="num">${s.restarts}</td><td class="num">${s.cpu}%</td><td class="num">${s.memory_mb} MB</td><td class="mono faint">${esc(s.revision)}</td></tr>`).join("")}</tbody></table></div>`;
    Charts.line($("#rq"), d.requests);
  },
  async d2(el) {
    const d = await GET("/ops/dash/2");
    el.innerHTML = `<div class="grid g2"><div class="card"><h3>Slowest operations <span class="right">p95, last 60 min</span></h3><div id="slow"></div></div>
      <div class="card"><h3>Top errors by code</h3><table class="t"><thead><tr><th>Service</th><th>Operation</th><th>Code</th><th class="num">Count</th></tr></thead><tbody>${d.errors.map((e) => `<tr><td class="mono">${esc(e.service)}</td><td>${esc(e.operation)}</td><td>${chip(e.code, "bad")}</td><td class="num">${e.count}</td></tr>`).join("") || '<tr><td colspan="4" class="faint">No errors.</td></tr>'}</tbody></table></div>
      <div class="card"><h3>Dependency latency</h3>${pctTable(d.dependency_latency, "ms", "dependency")}</div>
      <div class="card"><h3>Database query time by service</h3>${pctTable(d.db_query, "ms", "service")}<hr class="rule">${pctTable(d.db_by_statement, "ms", "statement")}</div>
      <div class="card"><h3>Dependency failures</h3><div id="df"></div></div><div class="card"><h3>Circuit breaker events</h3><div id="cb"></div></div></div>`;
    Charts.bars($("#slow"), d.slow_operations.slice(0, 10).map((o) => ({ label: `${o.service.replace("-service", "").replace("-agent", " ⟡")} ${o.operation}`, value: o.p95_ms, sub: `p50 ${o.p50_ms} ms · ${o.calls} calls` })), { unit: " ms", target: 800, title: "operation" });
    Charts.bars($("#df"), objItems(d.dependency_failures), { title: "dependency" });
    Charts.bars($("#cb"), objItems(d.circuit_events), { title: "event" });
  },
  async d3(el) { await viewClinicalDash(el); },
  async d4(el) {
    const d = await GET("/ops/dash/4");
    const pub = d.published.series.all || [], con = d.consumed.series.all || [];
    el.innerHTML = `<div class="grid g4" style="margin-bottom:16px">${kpi("Published · 60 min", pub.reduce((a, b) => a + b, 0))}${kpi("Consumed · 60 min", con.reduce((a, b) => a + b, 0))}
        ${kpi("Dead-lettered", d.subscriptions.reduce((a, s) => a + s.dead_letter, 0), d.subscriptions.some((s) => s.dead_letter) ? "warning" : "good")}${kpi("Outbox pending", typeof d.outbox_backlog === "object" ? Object.values(d.outbox_backlog).reduce((a, b) => a + b, 0) : d.outbox_backlog ?? 0)}</div>
      <div class="grid g2"><div class="card"><h3>Published vs consumed per minute</h3><div id="pc"></div></div><div class="card"><h3>Consumer latency (publish → processed)</h3>${typeof d.latency === "object" && d.latency && "p50" in d.latency ? pctTable({ all: d.latency }) : pctTable(d.latency, "ms", "subscription")}</div>
      <div class="card"><h3>Published by event type</h3><div id="pt"></div></div><div class="card"><h3>Subscriptions <span class="right">active · dead-letter · oldest</span></h3><div class="scroll" style="max-height:420px"><table class="t"><thead><tr><th>Topic / subscription</th><th class="num">Active</th><th class="num">DLQ</th><th class="num">Oldest</th></tr></thead><tbody>${d.subscriptions.map((s) => `
        <tr><td class="mono" style="font-size:12px">${esc(s.topic)}<span class="faint"> / ${esc(s.subscription)}</span></td><td class="num">${s.active}</td><td class="num">${s.dead_letter ? `<span class="status critical">${s.dead_letter}</span>` : 0}</td><td class="num">${s.oldest_age_s ? Math.round(s.oldest_age_s) + " s" : "–"}</td></tr>`).join("")}</tbody></table></div></div>
      <div class="card"><h3>Dead-lettered by reason</h3><div id="dl"></div></div><div class="card"><h3>Saga / workflow outcomes</h3><div id="sg"></div></div></div>`;
    Charts.line($("#pc"), { start: d.published.start, bucket_s: d.published.bucket_s, series: { published: pub, consumed: con } });
    Charts.bars($("#pt"), objItems(d.published_by_type), { title: "event type" });
    Charts.bars($("#dl"), objItems(typeof d.dead_lettered === "object" ? d.dead_lettered : {}), { title: "reason" });
    Charts.bars($("#sg"), objItems(typeof d.sagas === "object" ? d.sagas : {}), { title: "outcome" });
  },
  async d5(el) {
    const d = await GET("/ops/dash/5");
    const runs = Object.entries(d.runs).map(([a, v]) => ({ a, ok: v.ok || 0, blocked: v.blocked || 0, total: Object.values(v).reduce((x, y) => x + y, 0) }));
    // a guardrail block is the intended outcome, not a failure: success = ok / (runs that were not blocked)
    const judged = runs.filter((r) => r.total - r.blocked > 0);
    const tok = Object.entries(d.tokens || {}).reduce((s, [, v]) => s + (v.prompt || 0) + (v.completion || 0), 0);
    el.innerHTML = `<div class="grid g4" style="margin-bottom:16px">${kpi("Agent runs", runs.reduce((s, r) => s + r.total, 0))}${kpi("LLM calls", d.llm_calls || 0, null, `${Charts.fmt(tok)} tokens`)}
        ${kpi("Guardrail blocks", Object.values(d.guardrail_blocks || {}).reduce((a, b) => a + b, 0), null, "by design — see rules")}${kpi("Est. cost (USD)", "$" + Object.values(d.cost_usd || {}).reduce((a, b) => a + b, 0).toFixed(4), null, `429s: ${d.rate_429 || 0}`)}</div>
      <div class="grid g2"><div class="card"><h3>Runs per minute by agent</h3><div id="rs"></div></div><div class="card"><h3>Success rate by agent</h3><div class="faint" style="font-size:12px;margin:-4px 0 6px">completed ÷ runs not stopped by a guardrail</div><div id="sr"></div></div>
      <div class="card"><h3>Guardrail blocks by rule</h3><div id="gb"></div></div><div class="card"><h3>Human approvals</h3><div id="ap"></div><hr class="rule">${pctTable(Object.fromEntries(Object.entries(d.approval_wait || {}).map(([k, v]) => [k, { p50: v.p50 / 1000, p95: v.p95 / 1000, count: v.count }])), " s", "approval wait")}</div>
      <div class="card"><h3>Agent run duration</h3>${pctTable(d.duration, "ms", "agent")}</div><div class="card"><h3>Tokens by agent</h3><div id="tk"></div><hr class="rule"><h3>Model latency</h3>${pctTable(d.llm_latency, "ms", "deployment")}<h3 style="margin-top:12px">Retrieval (RAG)</h3>${d.rag ? `<div class="faint">p50 ${d.rag.p50} ms · p95 ${d.rag.p95} ms · ${d.rag.queries ?? ""} queries · ${d.rag.empty ?? 0} empty</div>` : ""}</div></div>`;
    if (d.runs_series) Charts.line($("#rs"), d.runs_series); else $("#rs").innerHTML = empty("No series");
    Charts.bars($("#sr"), judged.map((r) => ({ label: r.a, value: Math.round((r.ok / (r.total - r.blocked)) * 100), sub: `${r.ok}/${r.total - r.blocked} ok · ${r.blocked} blocked` })), { unit: "%", max: 100, title: "agent" });
    Charts.bars($("#gb"), objItems(d.guardrail_blocks), { title: "rule" });
    Charts.bars($("#ap"), objItems(d.approvals), { title: "outcome" });
    Charts.bars($("#tk"), Object.entries(d.tokens || {}).map(([k, v]) => ({ label: k, value: (v.prompt || 0) + (v.completion || 0), sub: `prompt ${v.prompt} · completion ${v.completion}` })), { title: "agent" });
  },
  async d6(el) {
    const d = await GET("/ops/dash/6");
    el.innerHTML = `<div class="grid g4" style="margin-bottom:16px">${kpi("Audit records", d.total_audit)}${kpi("Auth failures", Object.values(d.auth_failures || {}).reduce((a, b) => a + b, 0))}
        ${kpi("After-hours access", d.after_hours, d.after_hours ? "warning" : "good", `working hours ${d.working_hours?.join("–")}`)}${kpi("403 denials", d.forbidden.reduce((a, b) => a + b.count, 0))}</div>
      <div class="grid g2"><div class="card"><h3>Authentication failures by reason</h3><div id="af"></div></div><div class="card"><h3>Denied (403) by role and service</h3><div id="fb"></div></div>
      <div class="card"><h3>Access to restricted records <span class="right">by role / action</span></h3><div class="scroll" style="max-height:360px"><table class="t"><tbody>${d.restricted_access.map((r) => `<tr><td>${esc(r.role)}</td><td class="mono">${esc(r.action)}</td><td class="num">${r.count}</td></tr>`).join("")}</tbody></table></div></div>
      <div class="card"><h3>Most active actors <span class="right">pseudonymous ids</span></h3><div id="ta"></div></div></div>`;
    Charts.bars($("#af"), objItems(d.auth_failures), { title: "reason" });
    Charts.bars($("#fb"), d.forbidden.map((f) => ({ label: `${f.role} → ${f.service}`, value: f.count })), { title: "role → service" });
    Charts.bars($("#ta"), d.top_actors.map((a) => ({ label: `${a.actor} (${a.role})`, value: a.count })), { title: "actor" });
  },
  async traces(el) {
    if (MC.traceId) return drawTrace(el, MC.traceId);
    const [all, errs] = await Promise.all([GET("/ops/traces?limit=40"), GET("/ops/traces?limit=15&errors=true")]);
    const tbl = (rows) => `<table class="t"><thead><tr><th>Root operation</th><th>Services</th><th class="num">Spans</th><th class="num">Duration</th><th>When</th></tr></thead><tbody>${rows.map((t) => `
      <tr class="click" data-tr="${t.trace_id}"><td>${t.errors ? '<span class="status critical"></span>' : ""}<b>${esc(t.root)}</b><div class="faint mono" style="font-size:11px">${t.trace_id}</div></td><td>${t.services.slice(0, 5).map((s) => chip(s.replace("-service", "").replace("-agent", " ⟡"))).join(" ")}${t.services.length > 5 ? ` +${t.services.length - 5}` : ""}</td><td class="num">${t.spans}</td><td class="num">${Charts.fmt(t.duration_ms)} ms</td><td class="faint">${ago(new Date(t.start * 1000).toISOString())}</td></tr>`).join("")}</tbody></table>`;
    el.innerHTML = `${errs.length ? `<div class="card" style="margin-bottom:16px"><h3><span class="status critical">Failed traces</span></h3>${tbl(errs)}</div>` : ""}<div class="card"><h3>Recent end-to-end traces <span class="right">click for the waterfall</span></h3>${tbl(all)}</div>`;
    $$("[data-tr]", el).forEach((r) => (r.onclick = () => { MC.traceId = r.dataset.tr; drawTrace(el, MC.traceId); }));
  },
  async map(el) {
    const m = await GET("/ops/appmap");
    el.innerHTML = `<div class="card appmap"><h3>Application map <span class="right">from span parent/child links · last 60 min · red = errors</span></h3><div id="am"></div></div>`;
    drawMap($("#am"), m);
  },
  async logs(el) {
    el.innerHTML = `<div class="card"><form class="row" id="lf" style="margin-bottom:10px"><input class="i mono" name="correlation_id" placeholder="correlation id" value="${esc(MC.corr || "")}" style="width:200px">
        <input class="i" name="service" placeholder="service" style="width:170px"><select class="i" name="level" style="width:120px"><option value="">any level</option><option>ERROR</option><option>WARNING</option><option>INFO</option></select>
        <input class="i" name="event" placeholder="event, e.g. guardrail.blocked" style="width:220px"><button class="btn primary">Query</button></form><div id="ll"></div></div>`;
    const q = async (f) => {
      const p = new URLSearchParams(Object.entries(f).filter(([, v]) => v));
      const rows = await GET("/ops/logs?" + p.toString());
      $("#ll").innerHTML = rows.length ? rows.map((r) => `<div class="logline" data-t="${r.trace_id || ""}"><span class="faint">${r.ts.slice(11, 23)}</span> <span class="lv ${r.level}">${r.level}</span> <b>${esc(r.service)}</b> ${esc(r.event)} ${r.error_code ? chip(r.error_code, "bad") : ""} <span class="faint">${esc(JSON.stringify(Object.fromEntries(Object.entries(r).filter(([k]) => !["ts", "level", "service", "event", "trace_id", "span_id", "_t", "error_code"].includes(k)))))}</span></div>`).join("") : empty("No matching log records.");
      $$(".logline", el).forEach((l) => l.ondblclick = () => { if (l.dataset.t) { MC.tab = "traces"; MC.traceId = l.dataset.t; $$("#mct button").forEach((x) => x.classList.toggle("on", x.dataset.t === "traces")); TABS.traces($("#mc")); } });
    };
    $("#lf").onsubmit = (e) => { e.preventDefault(); run(e.submitter, () => q(Object.fromEntries(new FormData(e.target)))); };
    await q({ correlation_id: MC.corr || "" }); MC.corr = null;
    $("#ll").insertAdjacentHTML("beforebegin", `<div class="faint" style="font-size:12px;margin-bottom:6px">Double-click a line to open its trace.</div>`);
  },
  async alerts(el) {
    const a = await GET("/ops/alerts");
    el.innerHTML = `<div class="grid g-side"><div class="card"><h3>Alerts <span class="right">rules from section 7.7 · evaluated every 10 s · windows × ${a.window_scale}</span></h3>${a.alerts.length ? a.alerts.map((x) => `
      <div class="alert-row"><span class="status ${x.state === "resolved" ? "good" : sev(x.severity)}">Sev ${x.severity} · ${x.state}</span><div><b>${esc(x.title)}</b> <span class="mono faint">${esc(x.rule)}</span><div class="faint">${esc(x.target || "")} · ${esc(x.detail)} · fired ${new Date(x.fired_at * 1000).toLocaleTimeString()}${x.resolved_at ? " · resolved " + new Date(x.resolved_at * 1000).toLocaleTimeString() : ""}</div></div>
      ${x.state === "firing" && !x.acknowledged_at ? `<button class="btn sm" data-ack="${x.id}">Acknowledge</button>` : x.acknowledged_at ? chip("acked", "ok") : ""}</div>`).join("") : `<span class="status good">No alerts fired</span>`}</div>
      <div class="card"><h3>Action group notifications</h3>${a.notifications.slice(0, 25).map((n) => `<div style="padding:6px 0;border-bottom:1px solid var(--rule)"><div class="row"><span class="mono faint" style="font-size:11px">${new Date(n.ts * 1000).toLocaleTimeString()}</span>${chip(n.channel)}${st(n.status)}</div><div style="font-size:13px">${esc(n.summary)}</div></div>`).join("") || '<div class="faint">None.</div>'}</div></div>`;
    $$("[data-ack]", el).forEach((b) => (b.onclick = () => run(b, async () => { await POST(`/ops/alerts/${b.dataset.ack}/ack`); TABS.alerts(el); })));
  },
  async slo(el) {
    const s = await GET("/ops/slo");
    el.innerHTML = `<div class="card"><h3>Service level objectives <span class="right">error budget = 1 − target</span></h3><table class="t"><thead><tr><th>SLI</th><th class="num">Target</th><th class="num">Current</th><th>Error budget used</th><th>Window</th><th>State</th></tr></thead><tbody>${s.slos.map((x) => {
      const used = x.value == null ? null : Math.min(1, (1 - x.value) / Math.max(1e-9, 1 - x.target));
      return `<tr><td>${esc(x.sli)}</td><td class="num">${(x.target * 100).toFixed(1)}%</td><td class="num">${x.value == null ? "–" : (x.value * 100).toFixed(2) + "%"}</td>
        <td style="min-width:160px">${used == null ? "–" : `<div class="meter ${used > .75 ? "hot" : ""}"><i style="width:${Math.max(2, used * 100)}%"></i></div><span class="faint" style="font-size:11px">${Math.round(used * 100)}%</span>`}</td><td>${esc(x.window)}</td>
        <td>${x.value == null ? chip("no data") : `<span class="status ${x.value >= x.target ? "good" : "critical"}">${x.value >= x.target ? "Meeting" : "Breaching"}</span>`}</td></tr>`; }).join("")}</tbody></table></div>
      <div class="card" style="margin-top:16px"><h3>Incident drills recorded</h3>${s.drills.length ? `<table class="t"><thead><tr><th>Drill</th><th>Detected</th><th>MTTD</th><th>MTTR</th><th>Result</th></tr></thead><tbody>${s.drills.map((d) => `<tr><td>${esc(d.name || d.scenario)}</td><td>${esc(d.alert || "")}</td><td class="num">${d.mttd_s ?? "–"} s</td><td class="num">${d.mttr_s ?? "–"} s</td><td>${st(d.passed ? "completed" : "failed")}</td></tr>`).join("")}</tbody></table>` : '<div class="faint">Run <span class="mono">python scripts/drill.py all</span> to record the five drills.</div>'}</div>`;
  },
  async chaos(el) {
    const s = await GET("/control/status");
    el.innerHTML = `<div class="banner red" style="margin-bottom:16px"><span class="big">${ic("zap")}</span><div><b>Fault injection.</b> Stopping a service here is how drill 1 starts. The watchdog restarts crashed processes; a <i>stopped</i> service stays down until you start it.</div></div>
      <div class="card"><h3>Revisions & replicas <span class="right">supervisor control API (Container Apps stand-in)</span></h3><table class="t"><thead><tr><th>Component</th><th>State</th><th class="num">Port</th><th class="num">Restarts (15 m)</th><th>Revision</th><th></th></tr></thead><tbody>${s.processes.map((p) => `
        <tr><td class="mono">${esc(p.name)}</td><td><span class="status ${p.healthy ? "good" : p.running ? "warning" : "critical"}">${p.healthy ? "Healthy" : p.running ? "Starting" : p.stopped ? "Stopped" : "Down"}</span></td><td class="num">${p.port}</td><td class="num">${p.restarts_15m}</td><td class="mono faint">${esc(p.revision)}</td>
        <td class="row end">${["broker", "telemetry", "gateway"].includes(p.name) ? "" : p.stopped || !p.running ? `<button class="btn sm primary" data-start="${p.name}">Start</button>` : `<button class="btn sm danger" data-stop="${p.name}">Stop</button><button class="btn sm" data-restart="${p.name}">Restart</button>`}</td></tr>`).join("")}</tbody></table></div>
      <div class="card" style="margin-top:16px"><h3>Scripted drills</h3><div class="muted">The five drills from section 7.11 are scripted end-to-end (inject → detect → diagnose → recover → verify) and record MTTD/MTTR here:</div>
        <pre class="mono" style="background:var(--card-2);padding:10px;border-radius:8px;margin-top:8px">python scripts/drill.py 1   # Lab Service stopped (event backlog)
python scripts/drill.py 2   # Slow Appointment database (booking latency)
python scripts/drill.py 3   # Wrong model deployment for the Concierge Agent
python scripts/drill.py 4   # Expired and forged tokens (suspicious access)
python scripts/drill.py 5   # Malformed events -> dead-letter queue
python scripts/drill.py all</pre></div>`;
    const act = (verb) => $$(`[data-${verb}]`, el).forEach((b) => (b.onclick = () => run(b, async () => { await POST(`/control/${verb}/${b.dataset[verb]}`); toast(`${verb} ${b.dataset[verb]}`); setTimeout(() => TABS.chaos(el), 1500); })));
    act("stop"); act("start"); act("restart");
  },
};

function svcTile(s) {
  const st_ = !s.replicas ? "critical" : s.failure_rate > 0.05 ? "serious" : s.failure_rate > 0.01 || s.p95_ms > 800 ? "warning" : "good";
  return `<div class="svc-tile ${s.replicas ? "" : "down"}"><b title="${esc(s.service)}">${esc(s.service)}</b><span class="status ${st_}">${s.replicas ? `${s.req_per_min}/min · p95 ${Charts.fmt(s.p95_ms)} ms` : "no healthy replica"}</span><span class="faint">${(s.failure_rate * 100).toFixed(1)}% fail · ${s.restarts} restarts</span></div>`;
}

async function drawTrace(el, id) {
  const t = await GET(`/ops/traces/${id}`);
  const spans = t.spans.slice().sort((a, b) => a.start - b.start);
  const t0 = Math.min(...spans.map((s) => s.start)), t1 = Math.max(...spans.map((s) => s.start + s.duration_ms / 1000));
  const total = Math.max(1, (t1 - t0) * 1000);
  const kids = {}; spans.forEach((s) => (kids[s.parent_id || "root"] ||= []).push(s));
  const ids = new Set(spans.map((s) => s.span_id));
  const ordered = [];
  const walk = (s, d) => { ordered.push([s, d]); (kids[s.span_id] || []).forEach((c) => walk(c, d + 1)); };
  spans.filter((s) => !s.parent_id || !ids.has(s.parent_id)).forEach((s) => walk(s, 0));
  const kind = (s) => (s.status === "error" ? "err" : s.service.endsWith("-agent") || s.name.startsWith("agent.") || s.name.startsWith("tool.") || s.name.startsWith("llm") ? "agent" : s.name === "db.query" ? "db" : s.name.startsWith("event.") ? "event" : "");
  const services = [...new Set(spans.map((s) => s.service))];
  el.innerHTML = `<div class="card"><div class="row" style="margin-bottom:10px"><button class="btn sm" id="back">${ic("back", "sm")}Traces</button><h3 class="mono" style="font-size:14px">${esc(id)}</h3><span class="spacer"></span>${chip(spans.length + " spans")}${chip(Charts.fmt(total) + " ms")}${chip(services.length + " services")}</div>
    <div class="legend"><span><i class="sw" style="background:var(--accent)"></i>service</span><span><i class="sw" style="background:#9887ef"></i>agent / tool / model</span><span><i class="sw" style="background:#338ced"></i>database</span><span><i class="sw" style="background:#d28e05"></i>event</span><span><i class="sw" style="background:var(--st-critical)"></i>error</span></div>
    <div class="wf">${ordered.map(([s, d]) => `<div class="wf-row" title="${esc(JSON.stringify(s.attributes || {}))}"><div class="wf-name" style="padding-left:${d * 14}px">${s.status === "error" ? "✖ " : ""}${esc(s.name)}<span class="svc">${esc(s.service)}</span></div>
      <div class="wf-track"><div class="wf-bar ${kind(s)}" style="left:${((s.start - t0) * 1000 / total) * 100}%;width:${(s.duration_ms / total) * 100}%"></div></div><div class="wf-dur">${Charts.fmt(s.duration_ms)} ms</div></div>`).join("")}</div>
    <div class="faint" style="font-size:12px;margin-top:8px">Hover a row for its attributes (no personal data — patients appear only as pseudonymous patient_ref).</div></div>`;
  $("#back").onclick = () => { MC.traceId = null; TABS.traces(el); };
}

function drawMap(host, m) {
  const tiers = [["gateway"], ["orchestrator-agent", "concierge-agent", "triage-agent", "clinical-docs-agent", "lab-results-agent", "pharmacy-safety-agent", "billing-insurance-agent", "operations-agent"], ["mcp-servers"],
    ["identity-service", "patient-service", "doctor-staff-service", "appointment-service", "emr-service", "lab-service", "pharmacy-service", "billing-service", "bed-ward-service", "notification-service"]];
  const known = new Set(tiers.flat());
  const extra = m.nodes.map((n) => n.id).filter((n) => !known.has(n));
  if (extra.length) tiers.push(extra);
  const present = new Set(m.nodes.map((n) => n.id).concat(m.edges.flatMap((e) => [e.from, e.to])));
  const W = Math.max(900, host.clientWidth), rowH = 110, nodeW = Math.min(150, (W - 40) / 10 - 8), nodeH = 34;
  const pos = {};
  tiers.forEach((row, r) => { const items = row.filter((n) => present.has(n) || r === 0); items.forEach((n, i) => (pos[n] = { x: (W / (items.length + 1)) * (i + 1), y: 30 + r * rowH })); });
  const nodeInfo = Object.fromEntries(m.nodes.map((n) => [n.id, n]));
  const maxCalls = Math.max(1, ...m.edges.map((e) => e.calls));
  let svg = `<svg viewBox="0 0 ${W} ${tiers.length * rowH + 10}">`;
  for (const e of m.edges) {
    const a = pos[e.from], b = pos[e.to]; if (!a || !b || e.from === e.to) continue;
    const y1 = a.y + nodeH / 2, y2 = b.y - nodeH / 2, my = (y1 + y2) / 2;
    svg += `<path class="edge ${e.errors ? "err" : ""}" d="M${a.x},${y1} C${a.x},${my} ${b.x},${my} ${b.x},${y2}" stroke-width="${1 + (e.calls / maxCalls) * 4}"><title>${e.from} → ${e.to}: ${e.calls} calls, ${e.errors} errors, avg ${e.avg_ms} ms</title></path>`;
  }
  for (const [id, p] of Object.entries(pos)) {
    const n = nodeInfo[id] || { spans: 0, errors: 0 };
    svg += `<g class="node ${n.errors ? "err" : ""} ${id.endsWith("-agent") ? "agent" : ""}" transform="translate(${p.x - nodeW / 2},${p.y - nodeH / 2})"><rect width="${nodeW}" height="${nodeH}" rx="8"/><text x="${nodeW / 2}" y="14" text-anchor="middle">${esc(id.replace("-service", "").replace("-agent", " agent"))}</text><text x="${nodeW / 2}" y="27" text-anchor="middle" style="fill:var(--ink-3);font-size:10px">${n.spans} spans${n.errors ? ` · ${n.errors} err` : ""}</text><title>${id}</title></g>`;
  }
  host.innerHTML = svg + "</svg>" + `<div class="faint" style="font-size:12px">Tiers: gateway → agents → MCP tool servers → business services. Line width = call volume; hover an edge for calls, errors and average latency.</div>`;
}

VIEWS.sre.push({ id: "mission", label: "Mission control", ic: "dashboard", render: viewMission }, { id: "approvals", label: "Approvals audit", ic: "check", render: viewApprovals }, { id: "agents", label: "AI agents", ic: "bot", render: viewAgents });
