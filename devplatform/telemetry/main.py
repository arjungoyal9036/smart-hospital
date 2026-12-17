"""Local telemetry collector + alert engine (development stand-in for Application Insights, Log Analytics,
Azure Monitor alerts and action groups). In Azure the same spans/metrics/logs go to App Insights via the
Azure Monitor OpenTelemetry distro and the dashboards are the Workbooks in infra/monitoring/workbooks.

Stores spans, metric points, structured logs and audit records (separate table, separate API guarded by
role) for 24 h, serves the six dashboards (spec 7.6), the trace explorer, the application map, SLOs
(7.8), and evaluates the alert rules of 7.7 every 10 s, sending fired alerts to the action group."""
from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from common.auth import Caller, issue_token, require_role  # noqa: E402
from common.config import env, url_for  # noqa: E402

from common.config import DATA_DIR as DATA  # noqa: E402  (SH_DATA_DIR; /tmp/sh-data in containers)
DATA.mkdir(exist_ok=True)
SCALE = float(env("ALERT_WINDOW_SCALE", "0.3"))  # shrink alert windows for local drills (Azure: 1.0)
DAILY_TOKEN_BUDGET = int(env("DAILY_TOKEN_BUDGET", "400000"))
WORKING_HOURS = tuple(int(x) for x in env("WORKING_HOURS", "7-21").split("-"))
CRITICAL_SERVICES = ["gateway", "identity-service", "patient-service", "doctor-staff-service", "appointment-service",
                     "emr-service", "lab-service", "pharmacy-service", "billing-service", "bed-ward-service",
                     "notification-service", "mcp-servers", "orchestrator-agent", "concierge-agent", "triage-agent",
                     "clinical-docs-agent", "lab-results-agent", "pharmacy-safety-agent", "billing-insurance-agent",
                     "operations-agent"]
COST_PER_1K = {"prompt": 0.00025, "completion": 0.002}  # illustrative gpt-5-mini list pricing, USD

app = FastAPI(title="Local telemetry collector", version="1.0.0")
_lock = threading.RLock()
db = sqlite3.connect(DATA / "telemetry.db", check_same_thread=False, isolation_level=None)
db.execute("PRAGMA journal_mode=WAL")
db.executescript("""
CREATE TABLE IF NOT EXISTS spans(trace_id TEXT, span_id TEXT, parent_id TEXT, name TEXT, service TEXT, kind TEXT,
  start REAL, duration_ms REAL, status TEXT, attrs TEXT);
CREATE INDEX IF NOT EXISTS ix_spans_trace ON spans(trace_id);
CREATE INDEX IF NOT EXISTS ix_spans_start ON spans(start);
CREATE TABLE IF NOT EXISTS metrics(ts REAL, name TEXT, kind TEXT, value REAL, service TEXT, dims TEXT);
CREATE INDEX IF NOT EXISTS ix_metrics ON metrics(name, ts);
CREATE TABLE IF NOT EXISTS logs(ts REAL, service TEXT, level TEXT, event TEXT, correlation_id TEXT, trace_id TEXT, rec TEXT);
CREATE INDEX IF NOT EXISTS ix_logs_ts ON logs(ts);
CREATE INDEX IF NOT EXISTS ix_logs_cid ON logs(correlation_id);
CREATE INDEX IF NOT EXISTS ix_logs_event_ts ON logs(event, ts);
CREATE INDEX IF NOT EXISTS ix_logs_level_ts ON logs(level, ts);
CREATE TABLE IF NOT EXISTS audit(ts REAL, service TEXT, action TEXT, user_role TEXT, patient_ref TEXT, source TEXT, rec TEXT);
CREATE INDEX IF NOT EXISTS ix_audit_ts ON audit(ts);
CREATE TABLE IF NOT EXISTS availability(ts REAL, location TEXT, test TEXT, ok INTEGER, duration_ms REAL);
CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY AUTOINCREMENT, rule TEXT, severity INTEGER, title TEXT,
  detail TEXT, target TEXT, fired_at REAL, resolved_at REAL, acknowledged_at REAL, state TEXT);
CREATE TABLE IF NOT EXISTS notifications(ts REAL, alert_id INTEGER, channel TEXT, status TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS snapshots(ts REAL, kind TEXT, data TEXT);
""")


_readers = threading.local()


def q(sql, args=()):
    """Reads use a per-thread connection (WAL allows concurrent readers), so dashboard and agent queries
    never wait behind ingestion or alert evaluation, which hold _lock on the writer connection."""
    conn = getattr(_readers, "conn", None)
    if conn is None:
        conn = _readers.conn = sqlite3.connect(DATA / "telemetry.db", check_same_thread=False)
        conn.execute("PRAGMA query_only=1")
    return conn.execute(sql, args).fetchall()


def pct(values, p):
    if not values:
        return None
    v = sorted(values)
    k = max(0, min(len(v) - 1, int(round(p / 100 * (len(v) - 1)))))
    return round(v[k], 1)


# --------------------------------------------------------------------------------------- ingestion
@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/v1/ingest")
async def ingest(request: Request):
    body = await request.json()
    svc = body.get("service", "unknown")
    with _lock:
        for s in body.get("spans", []):
            db.execute("INSERT INTO spans VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (s["trace_id"], s["span_id"], s.get("parent_id"), s["name"], s.get("service", svc), s.get("kind"),
                        s["start"], s["duration_ms"], s["status"], json.dumps(s.get("attributes", {}))))
        for m in body.get("metrics", []):
            dims = m.get("dims", {})
            db.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?)",
                       (m["ts"], m["name"], m["kind"], m["value"], dims.get("service", svc), json.dumps(dims)))
        for r in body.get("logs", []):
            db.execute("INSERT INTO logs VALUES(?,?,?,?,?,?,?)",
                       (r.get("_t", time.time()), r.get("service", svc), r.get("level"), r.get("event"),
                        r.get("correlation_id"), r.get("trace_id"), json.dumps(r)))
        for a in body.get("audit", []):
            db.execute("INSERT INTO audit VALUES(?,?,?,?,?,?,?)",
                       (a.get("ts", time.time()), a.get("service", svc), a.get("action"), a.get("user_role"),
                        a.get("patient_ref"), a.get("source"), json.dumps(a)))
    return {"ok": True}


# --------------------------------------------------------------------------------------- helpers
def since(minutes: float) -> float:
    return time.time() - minutes * 60


_MP_CACHE: dict = {}


def metric_points(name, minutes, service=None):
    """Points for one metric. Dashboards ask for the same metric several times per refresh (e.g. one histogram
    grouped two ways), so parsed points are memoised for 3 s; alert evaluation is unaffected at that granularity."""
    key, now = (name, minutes, service), time.time()
    hit = _MP_CACHE.get(key)
    if hit and now - hit[0] < 3:
        return hit[1]
    pts = _metric_points(name, minutes, service)
    if len(_MP_CACHE) > 256:
        _MP_CACHE.clear()
    _MP_CACHE[key] = (now, pts)
    return pts


def _metric_points(name, minutes, service=None):
    sql = "SELECT ts, value, service, dims FROM metrics WHERE name=? AND ts>?"
    args = [name, since(minutes)]
    if service:
        sql += " AND service=?"
        args.append(service)
    return [(ts, v, s, json.loads(d)) for ts, v, s, d in q(sql, args)]


def sum_by(name, minutes, key, service=None):
    out = Counter()
    for _, v, s, d in metric_points(name, minutes, service):
        out[d.get(key, s) if key != "service" else (d.get("service") or s)] += v
    return dict(out)


def latest_gauge(name, key, minutes=1440):
    out = {}
    for _ts, v, s, d in sorted(metric_points(name, minutes), key=lambda x: x[0]):
        out[d.get(key, s)] = v
    return out


def hist_by(name, minutes, key, service=None):
    groups = defaultdict(list)
    for _, v, s, d in metric_points(name, minutes, service):
        groups[d.get(key, s)].append(v)
    return {k: {"p50": pct(vs, 50), "p95": pct(vs, 95), "count": len(vs)} for k, vs in groups.items()}


def series(name, minutes, bucket_s=60, key=None, agg="sum", service=None):
    pts = metric_points(name, minutes, service)
    start = since(minutes)
    nb = int(minutes * 60 // bucket_s) + 1
    groups = defaultdict(lambda: [[] for _ in range(nb)])
    for ts, v, s, d in pts:
        i = int((ts - start) // bucket_s)
        if 0 <= i < nb:
            groups[d.get(key, s) if key else "all"][i].append(v)
    out = {}
    for g, buckets in groups.items():
        if agg == "sum":
            out[g] = [round(sum(b), 2) for b in buckets]
        elif agg == "p95":
            out[g] = [pct(b, 95) or 0 for b in buckets]
        else:
            out[g] = [round(b[-1], 3) if b else None for b in buckets]
    return {"start": start, "bucket_s": bucket_s, "series": out}


def http_stats(minutes, service=None):
    per = defaultdict(lambda: {"total": 0, "failed": 0, "durations": []})
    for _, v, s, d in metric_points("sh.http.requests", minutes, service):
        per[d.get("service", s)]["total"] += v
        if d.get("success") == "false":
            per[d.get("service", s)]["failed"] += v
    for _, v, s, d in metric_points("sh.http.duration_ms", minutes, service):
        per[d.get("service", s)]["durations"].append(v)
    return per


# --------------------------------------------------------------------------------------- background pollers
STATE = {"broker": {}, "supervisor": {}, "last_eval": None}


def poll_loop():
    client = httpx.Client(timeout=2.0)
    tick = 0
    while True:
        tick += 1
        try:
            st = client.get(url_for("broker") + "/stats").json()
            STATE["broker"] = st
            now = time.time()
            with _lock:
                for s in st["subscriptions"]:
                    dims = json.dumps({"topic": s["topic"], "subscription": s["subscription"]})
                    db.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?)", (now, "sb.active", "gauge", s["active"], "broker", dims))
                    db.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?)", (now, "sb.dead_letter", "gauge", s["dead_letter"], "broker", dims))
                    db.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?)", (now, "sb.oldest_age_s", "gauge", s["oldest_age_s"], "broker", dims))
        except Exception:
            STATE["broker"] = {}
        try:
            STATE["supervisor"] = client.get(url_for("supervisor") + "/status").json()
            now = time.time()
            with _lock:
                for p in STATE["supervisor"].get("processes", []):
                    dims = json.dumps({"service": p["name"]})
                    db.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?)", (now, "platform.cpu_pct", "gauge", p.get("cpu", 0), p["name"], dims))
                    db.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?)", (now, "platform.memory_mb", "gauge", p.get("memory_mb", 0), p["name"], dims))
                    db.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?)", (now, "platform.healthy", "gauge", 1 if p.get("healthy") else 0, p["name"], dims))
        except Exception:
            STATE["supervisor"] = {}
        if tick % 3 == 0:
            availability_tests(client)
        if tick % 60 == 0:
            cutoff = time.time() - 24 * 3600
            with _lock:
                for t in ("spans", "metrics", "logs", "availability"):
                    col = "start" if t == "spans" else "ts"
                    db.execute(f"DELETE FROM {t} WHERE {col}<?", (cutoff,))
        time.sleep(5)


def availability_tests(client):
    """Two 'locations' run a liveness test and a synthetic transaction (search slots) through the gateway."""
    gw = env("GATEWAY_URL", "http://127.0.0.1:8000")
    tok = issue_token("synthetic-monitor", "service", ttl_min=5)
    tomorrow = datetime.fromtimestamp(time.time() + 86400).strftime("%Y-%m-%d")
    for loc in ("local-probe-a", "local-probe-b"):
        for test, path, hdr in (("gateway-health", "/health", {}),
                                ("search-slots", f"/api/appointment/slots?department=dermatology&date={tomorrow}",
                                 {"authorization": f"Bearer {tok}", "x-synthetic": "1"})):
            t0 = time.perf_counter()
            try:
                ok = client.get(gw + path, headers=hdr).status_code < 400
            except Exception:
                ok = False
            with _lock:
                db.execute("INSERT INTO availability VALUES(?,?,?,?,?)",
                           (time.time(), loc, test, 1 if ok else 0, (time.perf_counter() - t0) * 1000))


# --------------------------------------------------------------------------------------- alert engine (7.7)
def w(minutes):
    return max(1.0, minutes * SCALE)


def rule_checks():
    """Return list of (rule, severity, title, target, detail) currently breaching."""
    out = []
    sup = STATE.get("supervisor") or {}
    procs = {p["name"]: p for p in sup.get("processes", [])}
    # 1 Service down: no healthy replica, or availability test failing from 2 locations
    for name, p in procs.items():
        if name in CRITICAL_SERVICES and not p.get("healthy"):
            out.append(("service_down", 1, "Service down", name, "No healthy replica"))
    recent = q("SELECT location, test, ok FROM availability WHERE ts>? ORDER BY ts DESC", (since(1.5),))
    failing_locs = {loc for loc, test, ok in recent if not ok}
    if len(failing_locs) >= 2:
        out.append(("service_down", 1, "Service down", "availability-test", "Availability test failing from 2 locations"))
    # 2 High failure rate
    for svc, st in http_stats(w(5)).items():
        if st["total"] >= 10 and st["failed"] / st["total"] > 0.05:
            out.append(("high_failure_rate", 2, "High failure rate", svc,
                        f"{st['failed']:.0f}/{st['total']:.0f} failed ({100 * st['failed'] / st['total']:.1f}%)"))
    # 3 Booking latency
    bk = [v for _, v, s, d in metric_points("sh.http.duration_ms", w(10), "appointment-service")
          if d.get("route") == "POST /v1/appointments"]
    if len(bk) >= 5 and pct(bk, 95) > 800:
        out.append(("booking_latency", 3, "Booking latency", "appointment-service", f"p95 {pct(bk, 95):.0f} ms > 800 ms"))
    # 4 Dead-letter messages
    dl_recent = sum(v for _, v, s, d in metric_points("sh.events.dead_lettered", w(10)))
    oldest_dl = max([s.get("oldest_dead_letter_age_s", 0) for s in (STATE.get("broker") or {}).get("subscriptions", [])] or [0])
    if dl_recent > 5 or oldest_dl > w(15) * 60:
        out.append(("dead_letter", 2, "Dead-letter messages", "service-bus",
                    f"{dl_recent:.0f} dead-lettered in window; oldest {oldest_dl:.0f}s"))
    # 5 Event backlog on critical topics
    for s in (STATE.get("broker") or {}).get("subscriptions", []):
        if s["topic"] in ("lab-events", "emr-events") and s["oldest_age_s"] > w(2) * 60:
            out.append(("event_backlog", 2, "Event backlog", f"{s['topic']}/{s['subscription']}",
                        f"oldest message {s['oldest_age_s']:.0f}s, {s['active']} waiting"))
    # 6 Critical lab alert late
    late = sum(v for _, v, s, d in metric_points("sh.lab.critical_alerts", w(15)) if d.get("status") == "late")
    if late:
        out.append(("critical_lab_late", 1, "Critical lab alert late", "lab-service", f"{late:.0f} critical value(s) not acknowledged in time"))
    # 7 Container instability
    for name, p in procs.items():
        if p.get("restarts_15m", 0) > 3:
            out.append(("container_instability", 2, "Container instability", name, f"{p['restarts_15m']} restarts in 15 min"))
    # 8 Database pressure (local proxy: p95 query time; Azure: CPU > 85% / connections > 80%)
    for svc, st in hist_by("sh.db.query_ms", w(10), "service").items():
        if st["count"] >= 10 and (st["p95"] or 0) > 250:
            out.append(("db_pressure", 3, "Database pressure", svc, f"p95 query {st['p95']} ms"))
    # 9 LLM throttling
    nt = sum_by("sh.notifications", w(10), "status")
    attempts = sum(nt.values())
    if attempts >= 3 and (nt.get("failed", 0) + nt.get("retry", 0)) / attempts > 0.2:
        out.append(("notification_failures", 3, "Notification delivery failing", "notification-service",
                    f"{nt.get('retry', 0):.0f} retries, {nt.get('failed', 0):.0f} failed of {attempts:.0f} attempts"))
    calls = sum(v for _, v, s, d in metric_points("sh.llm.calls", w(10)))
    t429 = sum(v for _, v, s, d in metric_points("sh.llm.errors", w(10)) if d.get("code") == "429")
    if calls >= 5 and t429 / calls > 0.10:
        out.append(("llm_throttling", 3, "LLM throttling", "azure-openai", f"429 rate {100 * t429 / calls:.0f}%"))
    # 9b Agent failures (drill 3 signal)
    runs = sum_by("sh.agent.runs", w(10), "status")
    total_runs = sum(runs.values())
    if total_runs >= 3 and runs.get("failed", 0) / total_runs > 0.2:
        out.append(("agent_failures", 3, "Agent failures", "agents", f"{runs.get('failed', 0):.0f}/{total_runs:.0f} runs failed"))
    # 10 Guardrail spike (vs. hourly baseline over 24h)
    last_hour = sum(v for _, v, s, d in metric_points("sh.agent.guardrail_blocks", 60))
    day = sum(v for _, v, s, d in metric_points("sh.agent.guardrail_blocks", 1440))
    baseline = max(day / 24, 1)
    if last_hour >= 5 and last_hour > 3 * baseline:
        out.append(("guardrail_spike", 3, "Guardrail spike", "agents", f"{last_hour:.0f} blocks last hour vs baseline {baseline:.1f}"))
    # 11 Suspicious access
    rows = q("SELECT source, user_role FROM audit WHERE action='access.denied' AND ts>?", (since(w(5)),))
    by_src = Counter(r[0] or "unknown" for r in rows)
    by_role = Counter(r[1] or "anonymous" for r in rows)
    for k, n in list(by_src.items()) + [(f"role:{k}", n) for k, n in by_role.items()]:
        if n > 10:
            out.append(("suspicious_access", 2, "Suspicious access", k, f"{n} forbidden/unauthenticated calls in 5 min"))
            break
    hour = datetime.now().hour
    if not (WORKING_HOURS[0] <= hour < WORKING_HOURS[1]):
        n = q("SELECT COUNT(*) FROM audit WHERE ts>? AND action LIKE 'read.%' AND user_role NOT IN ('service','patient')", (since(10),))[0][0]
        if n:
            out.append(("suspicious_access", 2, "Suspicious access", "after-hours", f"{n} restricted reads outside working hours"))
    # 12 Token budget
    tokens_today = sum(v for _, v, s, d in metric_points("sh.llm.tokens", (time.time() - datetime.now().replace(hour=0, minute=0, second=0).timestamp()) / 60))
    if tokens_today > BUDGET["daily_tokens"] * 0.8:
        out.append(("token_budget", 3, "Token or cost budget", "agents",
                    f"{tokens_today:.0f} tokens today ({100 * tokens_today / BUDGET['daily_tokens']:.0f}% of budget)"))
    return out


BUDGET = {"daily_tokens": DAILY_TOKEN_BUDGET}


@app.post("/admin/token-budget")  # via the gateway: /api/ops/admin/token-budget
@app.post("/api/admin/token-budget")
def set_token_budget(body: dict, c: Caller = Depends(require_role("sre", "administrator"))):
    """Alert-coverage exercise: lower the daily token budget (like lowering an Azure budget amount to test its alert)."""
    BUDGET["daily_tokens"] = int(body.get("daily_tokens", DAILY_TOKEN_BUDGET))
    return BUDGET


def alert_loop():
    while True:
        try:
            evaluate_alerts()
        except Exception as exc:
            print(json.dumps({"level": "ERROR", "event": "alert.eval_failed", "error": str(exc)}), flush=True)
        time.sleep(10)


def evaluate_alerts():
    breaching = rule_checks()
    keys = {(r, t) for r, _, _, t, _ in breaching}
    now = time.time()
    STATE["last_eval"] = now
    with _lock:
        active = {(r, t): i for i, r, t in db.execute("SELECT id, rule, target FROM alerts WHERE state='fired'").fetchall()}
        for rule, sev, title, target, detail in breaching:
            if (rule, target) in active:
                db.execute("UPDATE alerts SET detail=? WHERE id=?", (detail, active[(rule, target)]))
                continue
            cur = db.execute("INSERT INTO alerts(rule,severity,title,detail,target,fired_at,state) VALUES(?,?,?,?,?,?,'fired')",
                             (rule, sev, title, detail, target, now))
            action_group(cur.lastrowid, sev, title, target, detail)
        for (rule, target), i in active.items():
            if (rule, target) not in keys:
                db.execute("UPDATE alerts SET state='resolved', resolved_at=? WHERE id=?", (now, i))


def action_group(alert_id, sev, title, target, detail):
    """ag-smarthospital: email (mock) + optional webhook (Teams or similar)."""
    summary = f"[Sev{sev}] {title} - {target}: {detail}"
    db.execute("INSERT INTO notifications VALUES(?,?,?,?,?)", (time.time(), alert_id, "email:oncall", "sent", summary))
    print(json.dumps({"level": "WARNING", "service": "telemetry", "event": "alert.fired", "alert_id": alert_id,
                      "severity": sev, "rule": title, "target": target}), flush=True)
    hook = env("ACTION_GROUP_WEBHOOK")
    if hook:
        try:
            httpx.post(hook, json={"text": summary}, timeout=3)
            db.execute("INSERT INTO notifications VALUES(?,?,?,?,?)", (time.time(), alert_id, "webhook", "sent", summary))
        except Exception:
            db.execute("INSERT INTO notifications VALUES(?,?,?,?,?)", (time.time(), alert_id, "webhook", "failed", summary))


@app.on_event("startup")
def _start():
    threading.Thread(target=poll_loop, daemon=True).start()
    threading.Thread(target=alert_loop, daemon=True).start()


# --------------------------------------------------------------------------------------- read APIs
OPS = require_role("sre", "administrator", "service")
SEC = require_role("administrator", "sre")  # audit store: security/compliance roles only


@app.get("/api/overview")
def overview(minutes: int = 60, c: Caller = Depends(OPS)):
    st = http_stats(minutes)
    total = sum(v["total"] for v in st.values())
    failed = sum(v["failed"] for v in st.values())
    durs = [d for v in st.values() for d in v["durations"]]
    active = q("SELECT COUNT(*) FROM alerts WHERE state='fired'")[0][0]
    traces = q("SELECT COUNT(DISTINCT trace_id) FROM spans WHERE start>?", (since(minutes),))[0][0]
    return {"requests": total, "failure_rate": round(failed / total, 4) if total else 0, "p95_ms": pct(durs, 95),
            "active_alerts": active, "traces": traces, "last_eval": STATE.get("last_eval")}


@app.get("/api/dash/1")
def dash_platform(minutes: int = 60, service: str | None = None, c: Caller = Depends(OPS)):
    st = http_stats(minutes, service)
    sup = STATE.get("supervisor") or {}
    procs = {p["name"]: p for p in sup.get("processes", [])}
    rows = []
    names = sorted(set(procs) | set(st)) if not service else [service]
    for n in names:
        s = st.get(n, {"total": 0, "failed": 0, "durations": []})
        p = procs.get(n, {})
        rows.append({"service": n, "replicas": 1 if p.get("healthy") else 0, "restarts": p.get("restarts", 0),
                     "cpu": p.get("cpu"), "memory_mb": p.get("memory_mb"), "revision": p.get("revision"),
                     "started_at": p.get("started_at"), "req_per_min": round(s["total"] / minutes, 2),
                     "failure_rate": round(s["failed"] / s["total"], 4) if s["total"] else 0,
                     "p95_ms": pct(s["durations"], 95)})
    avail = q("SELECT location, test, SUM(ok), COUNT(*), AVG(duration_ms) FROM availability WHERE ts>? GROUP BY location, test",
              (since(minutes),))
    return {"services": rows,
            "availability": [{"location": a, "test": t, "ok": o, "total": n, "avg_ms": round(d or 0, 1)} for a, t, o, n, d in avail],
            "requests": series("sh.http.requests", min(minutes, 120), 60, "service", service=service),
            "appmap": appmap(minutes)}


@app.get("/api/dash/2")
def dash_api(minutes: int = 60, service: str | None = None, c: Caller = Depends(OPS)):
    ops = defaultdict(list)
    for _, v, s, d in metric_points("sh.http.duration_ms", minutes, service):
        ops[(d.get("service", s), d.get("route"))].append(v)
    slow = sorted(({"service": k[0], "operation": k[1], "p95_ms": pct(v, 95), "p50_ms": pct(v, 50), "calls": len(v)}
                   for k, v in ops.items()), key=lambda r: -(r["p95_ms"] or 0))[:15]
    errs = Counter()
    for (rec,) in q("SELECT rec FROM logs WHERE ts>? AND level IN ('WARNING','ERROR','CRITICAL')", (since(minutes),)):
        r = json.loads(rec)
        if r.get("error_code") and (not service or r.get("service") == service):
            errs[(r.get("service"), r.get("operation") or r.get("event"), r["error_code"])] += 1
    return {"slow_operations": slow,
            "errors": [{"service": k[0], "operation": k[1], "code": k[2], "count": n} for k, n in errs.most_common(25)],
            "db_query": hist_by("sh.db.query_ms", minutes, "service", service),
            "db_by_statement": hist_by("sh.db.query_ms", minutes, "statement", service),
            "dependency_failures": sum_by("sh.dependency.failures", minutes, "target"),
            "dependency_latency": hist_by("sh.dependency.duration_ms", minutes, "target"),
            "circuit_events": [{"ts": ts, "target": d.get("target"), "state": d.get("state")}
                               for ts, v, s, d in metric_points("sh.circuit.events", minutes)][-30:],
            "cache": {"status": "not deployed (Redis optional in spec; slot search is served from PostgreSQL)"}}


@app.get("/api/dash/3")
def dash_clinical(minutes: int = 1440, c: Caller = Depends(OPS)):
    booked = sum_by("sh.appointments.booked", minutes, "channel")
    booked_dept = sum_by("sh.appointments.booked", minutes, "department")
    noshow = sum_by("sh.appointments.noshow", minutes, "department")
    total_booked = sum(booked.values())
    crit = sum_by("sh.lab.critical_alerts", minutes, "status")
    return {"booked_by_channel": booked, "booked_by_department": booked_dept,
            "noshow_rate": round(sum(noshow.values()) / total_booked, 3) if total_booked else 0, "noshow_by_department": noshow,
            "opd_wait": hist_by("sh.opd.wait_ms", minutes, "department"),
            "lab_turnaround": hist_by("sh.lab.turnaround_ms", minutes, "test_group"),
            "critical_alerts": crit, "critical_ack": hist_by("sh.lab.critical_ack_ms", minutes, "status"),
            "bed_occupancy": latest_gauge("sh.beds.occupancy_ratio", "ward"),
            "stock_low": sum_by("sh.pharmacy.stock_low", minutes, "category"),
            "prescriptions": sum(sum_by("sh.prescriptions.issued", minutes, "service").values()),
            "invoices": sum_by("sh.invoices.generated", minutes, "type"),
            "bookings_series": series("sh.appointments.booked", min(minutes, 240), 300, "channel"),
            "wait_series": series("sh.opd.wait_ms", min(minutes, 240), 300, None, "p95")}


@app.get("/api/dash/4")
def dash_messaging(minutes: int = 60, c: Caller = Depends(OPS)):
    sagas = defaultdict(dict)
    for ts, _cid, rec in q("SELECT ts, correlation_id, rec FROM logs WHERE ts>? AND event IN ('event.published')", (since(max(minutes, 240)),)):
        r = json.loads(rec)
        if r.get("event_type") in ("PatientAdmitted", "PatientDischarged", "InvoiceGenerated") and r.get("patient_ref"):
            sagas[r["patient_ref"]].setdefault(r["event_type"], ts)
    saga_rows = [{"patient_ref": k, "admitted": "PatientAdmitted" in v, "discharged": "PatientDischarged" in v,
                  "invoiced": "InvoiceGenerated" in v} for k, v in list(sagas.items())[-20:]]
    return {"subscriptions": (STATE.get("broker") or {}).get("subscriptions", []),
            "published": series("sh.events.published", min(minutes, 120), 60),
            "consumed": series("sh.events.consumed", min(minutes, 120), 60),
            "published_by_type": sum_by("sh.events.published", minutes, "event_type"),
            "consumed_by_type": sum_by("sh.events.consumed", minutes, "event_type"),
            "dead_lettered": sum_by("sh.events.dead_lettered", minutes, "event_type"),
            "latency": hist_by("sh.events.latency_ms", minutes, "event_type"),
            "outbox_backlog": latest_gauge("sh.outbox.pending", "service", 10),
            "sagas": saga_rows}


@app.get("/api/dash/5")
def dash_agents(minutes: int = 1440, c: Caller = Depends(OPS)):
    runs = defaultdict(Counter)
    for _, v, _s, d in metric_points("sh.agent.runs", minutes):
        runs[d.get("agent")][d.get("status")] += v
    tokens = defaultdict(Counter)
    for _, v, _s, d in metric_points("sh.llm.tokens", minutes):
        tokens[d.get("agent")][d.get("kind")] += v
    cost = {a: round(t.get("prompt", 0) / 1000 * COST_PER_1K["prompt"] + t.get("completion", 0) / 1000 * COST_PER_1K["completion"], 4)
            for a, t in tokens.items()}
    rag = metric_points("sh.rag.latency_ms", minutes)
    rag_empty = sum(v for _, v, s, d in metric_points("sh.rag.empty", minutes))
    calls = sum(v for _, v, s, d in metric_points("sh.llm.calls", minutes))
    errs = sum_by("sh.llm.errors", minutes, "code")
    return {"runs": {a: dict(c) for a, c in runs.items()},
            "duration": hist_by("sh.agent.duration_ms", minutes, "agent"),
            "guardrail_blocks": sum_by("sh.agent.guardrail_blocks", minutes, "rule"),
            "guardrail_by_agent": sum_by("sh.agent.guardrail_blocks", minutes, "agent"),
            "approvals": sum_by("sh.agent.approvals", minutes, "outcome"),
            "approval_wait": hist_by("sh.agent.approval_wait_ms", minutes, "agent"),
            "tokens": {a: dict(t) for a, t in tokens.items()}, "cost_usd": cost,
            "llm_latency": hist_by("sh.llm.latency_ms", minutes, "deployment"),
            "llm_calls": calls, "llm_errors": errs,
            "rate_429": round(errs.get("429", 0) / calls, 4) if calls else 0,
            "rag": {"p50": pct([p[1] for p in rag], 50), "p95": pct([p[1] for p in rag], 95), "queries": len(rag),
                    "empty_rate": round(rag_empty / len(rag), 3) if rag else 0},
            "runs_series": series("sh.agent.runs", min(minutes, 240), 300, "status")}


@app.get("/api/dash/6")
def dash_security(minutes: int = 1440, c: Caller = Depends(SEC)):
    fails = sum_by("sh.auth.failures", minutes, "reason")
    denied = q("SELECT user_role, service, COUNT(*) FROM audit WHERE action='access.denied' AND ts>? GROUP BY user_role, service",
               (since(minutes),))
    access = q("SELECT user_role, action, COUNT(*) FROM audit WHERE ts>? AND action!='access.denied' GROUP BY user_role, action",
               (since(minutes),))
    after = 0
    for (ts,) in q("SELECT ts FROM audit WHERE ts>? AND action!='access.denied'", (since(minutes),)):
        h = datetime.fromtimestamp(ts).hour
        if not (WORKING_HOURS[0] <= h < WORKING_HOURS[1]):
            after += 1
    top = q("SELECT json_extract(rec,'$.actor'), user_role, COUNT(*) n FROM audit WHERE ts>? GROUP BY 1,2 ORDER BY n DESC LIMIT 10",
            (since(minutes),))
    vol = q("SELECT CAST((ts-?)/300 AS INT) b, COUNT(*) FROM audit WHERE ts>? GROUP BY b", (since(min(minutes, 240)), since(min(minutes, 240))))
    return {"auth_failures": fails,
            "forbidden": [{"role": r or "anonymous", "service": s, "count": n} for r, s, n in denied],
            "restricted_access": [{"role": r, "action": a, "count": n} for r, a, n in access],
            "after_hours": after, "working_hours": WORKING_HOURS,
            "top_actors": [{"actor": a, "role": r, "count": n} for a, r, n in top],
            "audit_volume": {"bucket_s": 300, "buckets": dict(vol)},
            "total_audit": q("SELECT COUNT(*) FROM audit WHERE ts>?", (since(minutes),))[0][0]}


@app.get("/api/audit")
def audit_list(limit: int = 100, c: Caller = Depends(SEC)):
    rows = q("SELECT rec FROM audit ORDER BY ts DESC LIMIT ?", (limit,))
    return [json.loads(r[0]) for r in rows]


def appmap(minutes=60):
    rows = q("SELECT c.service, p.service, COUNT(*), SUM(CASE WHEN c.status='error' THEN 1 ELSE 0 END), AVG(c.duration_ms) "
             "FROM spans c JOIN spans p ON c.parent_id=p.span_id AND c.trace_id=p.trace_id "
             "WHERE c.start>? AND c.service!=p.service GROUP BY c.service, p.service", (since(minutes),))
    nodes = q("SELECT service, COUNT(*), SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) FROM spans WHERE start>? GROUP BY service",
              (since(minutes),))
    return {"nodes": [{"id": s, "spans": n, "errors": e} for s, n, e in nodes],
            "edges": [{"from": p, "to": cs, "calls": n, "errors": e, "avg_ms": round(a or 0, 1)} for cs, p, n, e, a in rows]}


@app.get("/api/appmap")
def appmap_api(minutes: int = 60, c: Caller = Depends(OPS)):
    return appmap(minutes)


@app.get("/api/traces")
def traces(limit: int = 40, service: str | None = None, name: str | None = None, errors: bool = False,
           c: Caller = Depends(OPS)):
    # Newest root spans first (uses ix_spans_start, so cost does not grow with the size of the table), then
    # aggregate only those traces. Scanning and grouping every span of the last 4 h was too slow after a load test.
    scan = max(limit * 25, 400)
    roots = [r[0] for r in q("SELECT trace_id FROM spans WHERE start>? AND parent_id IS NULL ORDER BY start DESC LIMIT ?",
                             (since(240), scan))]
    tids = list(dict.fromkeys(roots))
    if not tids:
        return []
    sql = ("SELECT trace_id, MIN(start), MAX(start+duration_ms/1000.0), COUNT(*), GROUP_CONCAT(DISTINCT service), "
           f"SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) FROM spans WHERE trace_id IN ({','.join('?' * len(tids))}) GROUP BY trace_id ")
    having = ["COUNT(*)>2"]
    args = list(tids)
    if service:
        having.append("GROUP_CONCAT(DISTINCT service) LIKE ?")
        args.append(f"%{service}%")
    if errors:
        having.append("SUM(CASE WHEN status='error' THEN 1 ELSE 0 END)>0")
    sql += "HAVING " + " AND ".join(having) + " ORDER BY MIN(start) DESC LIMIT ?"
    args.append(limit * 3)
    out = []
    for tid, st, en, n, svcs, errs in q(sql, args):
        root = q("SELECT name, service FROM spans WHERE trace_id=? ORDER BY (parent_id IS NULL) DESC, start ASC LIMIT 1", (tid,))
        rname = root[0][0] if root else "?"
        if rname in ("probe",) or (name and name.lower() not in rname.lower()):
            continue
        out.append({"trace_id": tid, "start": st, "duration_ms": round((en - st) * 1000, 1), "spans": n,
                    "services": sorted(set((svcs or "").split(","))), "errors": errs, "root": rname,
                    "root_service": root[0][1] if root else None})
        if len(out) >= limit:
            break
    return out


@app.get("/api/traces/{trace_id}")
def trace_detail(trace_id: str, c: Caller = Depends(OPS)):
    rows = q("SELECT span_id, parent_id, name, service, kind, start, duration_ms, status, attrs FROM spans WHERE trace_id=? ORDER BY start",
             (trace_id,))
    if not rows:
        raise HTTPException(404, "trace not found")
    spans = [{"span_id": r[0], "parent_id": r[1], "name": r[2], "service": r[3], "kind": r[4], "start": r[5],
              "duration_ms": r[6], "status": r[7], "attributes": json.loads(r[8])} for r in rows]
    logs = [json.loads(r[0]) for r in q("SELECT rec FROM logs WHERE trace_id=? ORDER BY ts LIMIT 200", (trace_id,))]
    return {"trace_id": trace_id, "spans": spans, "logs": logs}


@app.get("/api/logs")
def logs(correlation_id: str | None = None, service: str | None = None, level: str | None = None,
         event: str | None = None, minutes: int = 60, limit: int = 200, c: Caller = Depends(OPS)):
    sql, args = "SELECT rec FROM logs WHERE ts>?", [since(minutes)]
    if correlation_id:
        sql, args = "SELECT rec FROM logs WHERE correlation_id=?", [correlation_id]
    if service:
        sql += " AND service=?"
        args.append(service)
    if level:
        sql += " AND level=?"
        args.append(level.upper())
    if event:
        sql += " AND event LIKE ?"
        args.append(f"%{event}%")
    sql += " ORDER BY ts DESC LIMIT ?"
    args.append(limit)
    return [json.loads(r[0]) for r in q(sql, args)]


@app.get("/api/alerts")
def alerts(c: Caller = Depends(OPS)):
    rows = q("SELECT id, rule, severity, title, detail, target, fired_at, resolved_at, acknowledged_at, state FROM alerts ORDER BY id DESC LIMIT 100")
    notes = q("SELECT ts, alert_id, channel, status, summary FROM notifications ORDER BY ts DESC LIMIT 50")
    return {"alerts": [dict(zip(["id", "rule", "severity", "title", "detail", "target", "fired_at", "resolved_at",
                                 "acknowledged_at", "state"], r)) for r in rows],
            "notifications": [dict(zip(["ts", "alert_id", "channel", "status", "summary"], r)) for r in notes],
            "window_scale": SCALE, "last_eval": STATE.get("last_eval")}


@app.post("/api/alerts/{alert_id}/ack")
def ack(alert_id: int, c: Caller = Depends(require_role("sre", "administrator"))):
    with _lock:
        db.execute("UPDATE alerts SET acknowledged_at=? WHERE id=?", (time.time(), alert_id))
    return {"ok": True}


@app.get("/api/slo")
def slo(c: Caller = Depends(OPS)):
    def ratio(good, total):
        return round(good / total, 5) if total else None
    av = q("SELECT SUM(ok), COUNT(*) FROM availability WHERE test='gateway-health' AND ts>?", (since(30 * 1440),))[0]
    bk = [v for _, v, s, d in metric_points("sh.http.duration_ms", 30 * 1440, "appointment-service") if d.get("route") == "POST /v1/appointments"]
    bk_req = [(v, d) for _, v, s, d in metric_points("sh.http.requests", 30 * 1440, "appointment-service") if d.get("route") == "POST /v1/appointments"]
    bk_total = sum(v for v, d in bk_req)
    bk_ok = sum(v for v, d in bk_req if d.get("success") == "true")
    lab = [v for _, v, s, d in metric_points("sh.events.latency_ms", 7 * 1440) if d.get("event_type") == "LabResultReady"]
    crit = [v for _, v, s, d in metric_points("sh.lab.critical_delivery_ms", 7 * 1440)]
    pub = sum(v for _, v, s, d in metric_points("sh.events.consumed", 7 * 1440))
    dead = sum(v for _, v, s, d in metric_points("sh.events.dead_lettered", 7 * 1440))
    runs = sum_by("sh.agent.runs", 7 * 1440, "status")
    tot_runs = sum(runs.values())
    drills = [d for d in (json.loads(r[0]) for r in q("SELECT data FROM snapshots WHERE kind='drill' ORDER BY ts DESC LIMIT 40")) if "scenario" in d and "mttr_s" in d][:10]
    return {"slos": [
        {"sli": "Gateway availability (successful health checks)", "target": 0.995, "window": "30d", "value": ratio(av[0] or 0, av[1])},
        {"sli": "Booking API requests faster than 800 ms", "target": 0.95, "window": "30d", "value": ratio(len([v for v in bk if v < 800]), len(bk))},
        {"sli": "Booking requests succeeding (non-5xx)", "target": 0.99, "window": "30d", "value": ratio(bk_ok, bk_total)},
        {"sli": "Lab results delivered to EMR within 60 s of entry", "target": 0.95, "window": "7d", "value": ratio(len([v for v in lab if v < 60000]), len(lab))},
        {"sli": "Critical lab alerts delivered to a doctor within 1 minute", "target": 0.99, "window": "7d", "value": ratio(len([v for v in crit if v < 60000]), len(crit))},
        {"sli": "Events processed without dead-lettering", "target": 0.999, "window": "7d", "value": ratio(pub, pub + dead)},
        {"sli": "Agent requests completed without system error", "target": 0.97, "window": "7d", "value": ratio(tot_runs - runs.get("failed", 0), tot_runs)},
        {"sli": "Time to detect a simulated incident (drill)", "target": "<= 5 min", "window": "per drill",
         "value": f"{max(d['mttd_s'] for d in drills if d.get('mttd_s') is not None)} s (worst of {len(drills)})"
         if any(d.get("mttd_s") is not None for d in drills) else None}],
        "drills": drills}


@app.post("/api/drills")
def record_drill(body: dict, c: Caller = Depends(OPS)):
    with _lock:
        db.execute("INSERT INTO snapshots VALUES(?,?,?)", (time.time(), "drill", json.dumps(body)))
    return {"ok": True}


@app.get("/api/search")
def search(q_: str = "", c: Caller = Depends(OPS)):
    """Privacy test T9: count occurrences of a string anywhere in telemetry."""
    if not q_:
        return {"hits": 0}
    like = f"%{q_}%"
    hits = {
        "logs": q("SELECT COUNT(*) FROM logs WHERE rec LIKE ?", (like,))[0][0],
        "spans": q("SELECT COUNT(*) FROM spans WHERE attrs LIKE ? OR name LIKE ?", (like, like))[0][0],
        "metrics": q("SELECT COUNT(*) FROM metrics WHERE dims LIKE ?", (like,))[0][0],
    }
    return {"query_length": len(q_), "hits": hits, "total": sum(hits.values())}


@app.get("/api/metrics/query")
def metrics_query(name: str, minutes: int = 60, by: str | None = None, agg: str = "sum", c: Caller = Depends(OPS)):
    """Generic metric query used by the Operations Agent (every figure traces to a query)."""
    if agg == "sum":
        return {"query": f"sum({name}) by {by} [{minutes}m]", "result": sum_by(name, minutes, by or "service")}
    if agg == "hist":
        return {"query": f"percentiles({name}) by {by} [{minutes}m]", "result": hist_by(name, minutes, by or "service")}
    return {"query": f"latest({name}) by {by}", "result": latest_gauge(name, by or "service", minutes)}
