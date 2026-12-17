"""Incident drills (spec 7.10): inject -> detect (alert) -> diagnose (logs/traces) -> recover -> verify.

    python scripts/drill.py 1|2|3|4|5|all

Each drill measures MTTD (fault injected -> alert fired) and MTTR (fault injected -> service verified healthy),
collects evidence (alert, correlated log records, failing trace ids) and records the result in the collector
(GET /api/ops/slo -> drills; Mission control -> SLOs). Results are also written to docs/evidence/drill-<n>.json,
which feed docs/incident-drill-report.md. Locally, alert windows are scaled by ALERT_WINDOW_SCALE (0.3)."""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "e2e"))
sys.path.insert(0, str(ROOT))
from scenarios import H, _tok as TOKENS, c as client  # noqa: E402

GW = os.getenv("SH_GATEWAY", "http://127.0.0.1:8000") + "/api"
DIRECT = {"emr": "http://127.0.0.1:8005", "appointment": "http://127.0.0.1:8004", "notification": "http://127.0.0.1:8010",
          "triage": "http://127.0.0.1:8042", "concierge": "http://127.0.0.1:8041", "broker": "http://127.0.0.1:8020"}
TIMEOUT_S = int(os.getenv("DRILL_TIMEOUT_S", "420"))


def say(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def gw(method, path, user="sre", **kw):
    return client.request(method, GW + path, headers=H(user), **kw)


def direct(method, svc, path, **kw):
    return httpx.request(method, DIRECT[svc] + path, headers=H("sre"), timeout=20, **kw)


def alerts():
    r = gw("GET", "/ops/alerts")
    if r.status_code == 401:  # token expired during a long drill: log in again
        TOKENS.pop("sre", None)
        r = gw("GET", "/ops/alerts")
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if "alerts" not in body:
        say(f"  (alert poll returned {r.status_code}: {str(body)[:120]} - retrying)")
        return []
    return body["alerts"]


def wait_alert(rule, since, traffic, target=None):
    end = time.time() + TIMEOUT_S
    while time.time() < end:
        traffic()
        for a in alerts():
            if a["rule"] == rule and a["fired_at"] >= since - 1 and (target is None or a["target"] == target):
                return a
        time.sleep(3)
    return None


def wait_resolved(alert_id, traffic):
    end = time.time() + TIMEOUT_S
    while time.time() < end:
        traffic()
        a = next((x for x in alerts() if x["id"] == alert_id), None)
        if a and a["state"] == "resolved":
            return a
        time.sleep(4)
    return None


def evidence_logs(**params):
    r = gw("GET", "/ops/logs", params={"minutes": 15, "limit": 50, **params})
    return [{k: v for k, v in x.items() if k in ("ts", "service", "event", "error_code", "trace_id", "correlation_id", "code", "dependency")}
            for x in r.json()[:6]]


def failing_traces():
    return [t["trace_id"] for t in gw("GET", "/ops/traces", params={"errors": True, "limit": 5}).json()]


def run_drill(n, name, rule, inject, traffic, recover, verify, target=None, diagnose=None):
    say(f"DRILL {n}: {name}")
    gw("POST", "/ops/drills", json={"event": "drill.started", "scenario": n, "name": name, "ts": time.time()})
    t0 = time.time()
    inject()
    say("  fault injected; generating traffic and waiting for the alert...")
    alert = wait_alert(rule, t0, traffic, target)
    t_detect = time.time()
    if alert:
        say(f"  DETECTED: Sev{alert['severity']} '{alert['title']}' on {alert['target']} after {t_detect - t0:.0f}s - {alert['detail']}")
    else:
        say("  alert did not fire within the timeout")
    diag = diagnose() if diagnose else {}
    diag["failing_traces"] = failing_traces()
    say(f"  diagnosis evidence: {json.dumps(diag)[:300]}")
    recover()
    say("  recovery action applied; verifying...")
    ok, end = False, time.time() + 120
    while time.time() < end and not ok:
        ok = verify()
        if not ok:
            time.sleep(3)
    t_verified = time.time()
    resolved = wait_resolved(alert["id"], traffic) if alert else None
    t_resolved = time.time()
    res = {"scenario": n, "name": name, "rule": rule, "alert": alert["title"] if alert else None, "alert_target": alert["target"] if alert else None,
           "mttd_s": round(t_detect - t0) if alert else None, "mttr_s": round(t_verified - t0), "alert_resolved_s": round(t_resolved - t0) if resolved else None,
           "passed": bool(alert and ok and resolved), "verified": ok, "evidence": diag, "window_scale": float(os.getenv("ALERT_WINDOW_SCALE", "0.3")),
           "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    gw("POST", "/ops/drills", json=res)
    (ROOT / "docs" / "evidence").mkdir(parents=True, exist_ok=True)
    (ROOT / "docs" / "evidence" / f"drill-{n}.json").write_text(json.dumps(res, indent=2))
    say(f"  RESULT: {'PASSED' if res['passed'] else 'FAILED'}  MTTD {res['mttd_s']}s  MTTR {res['mttr_s']}s  alert resolved {res['alert_resolved_s']}s")
    return res


TOMORROW = (date.today() + timedelta(days=1)).isoformat()


def slots_ok():
    return gw("GET", "/appointment/slots", "reception", params={"department": "cardiology", "date": TOMORROW}).status_code == 200


# ------------------------------------------------------------------ drill 1: stop the Lab Service (spec 7.11 #1)
def drill1():
    orders, enc = [], {}

    def inject():
        enc.update(gw("POST", "/emr/encounters", "doctor", json={"patient_id": "P-1005", "complaint": "Routine bloods (drill 1)",
                                                                 "department": "general_medicine"}).json())
        gw("POST", "/control/stop/lab-service")

    def traffic():  # doctors keep ordering tests while the Lab Service is down: LabOrdered events queue up
        r = gw("POST", f"/emr/encounters/{enc['id']}/orders", "doctor", json={"tests": ["HB"]})
        if r.status_code == 201:
            orders.append(r.json()["id"])

    def backlog():
        return next((s for s in httpx.get(f"{DIRECT['broker']}/stats", timeout=10).json()["subscriptions"]
                     if s["topic"] == "emr-events" and s["subscription"] == "lab-service"), {})

    def verify():  # backlog drained and every order placed during the outage reached the Lab Service (no lost events)
        if backlog().get("active", 1) or backlog().get("dead_letter"):
            return False
        return all(gw("GET", f"/lab/orders/{o}", "lab").status_code == 200 for o in orders)

    def diagnose():
        return {"backlog": backlog(), "orders_during_outage": len(orders),
                "supervisor": next(p for p in gw("GET", "/control/status").json()["processes"] if p["name"] == "lab-service"),
                "gateway_errors": evidence_logs(service="gateway", level="ERROR")}
    return run_drill(1, "Lab Service stopped", "event_backlog", inject=inject, traffic=traffic,
                     recover=lambda: gw("POST", "/control/start/lab-service"), verify=verify, target="emr-events/lab-service", diagnose=diagnose)


# ------------------------------------------------------------------ drill 2: slow Appointment database (spec 7.11 #2)
def book_and_cancel(day_offset=4):
    for ahead in range(day_offset, day_offset + 10):
        day = (date.today() + timedelta(days=ahead)).isoformat()
        slots = gw("GET", "/appointment/slots", "reception", params={"department": "general_medicine", "date": day}).json()
        if slots:
            break
    t = time.time()
    r = gw("POST", "/appointment/appointments", "reception", json={"patient_id": "P-1030", "slot_id": slots[0]["slot_id"], "channel": "reception"})
    ms = (time.time() - t) * 1000
    if r.status_code == 201:
        gw("POST", f"/appointment/appointments/{r.json()['id']}/cancel", "reception", json={"reason": "drill"})
    return r.status_code, ms


def drill2():
    before = {}

    def inject():
        before["booking_ms"] = round(book_and_cancel()[1])
        direct("POST", "appointment", "/admin/chaos", json={"db_delay_ms": 250})

    def traffic():
        for _ in range(2):
            book_and_cancel()

    def verify():
        code, ms = book_and_cancel()
        before["after_ms"] = round(ms)
        return code == 201 and ms < 800

    def diagnose():
        d2 = gw("GET", "/ops/dash/2").json()
        return {"slow_ops": [o for o in d2["slow_operations"] if o["service"] == "appointment-service"][:3],
                "db_alerts": [a["title"] + " " + a["target"] for a in alerts() if a["state"] == "firing"],
                "traces_with_db_query": [t["trace_id"] for t in gw("GET", "/ops/traces", params={"service": "appointment-service", "name": "db.query", "limit": 3}).json()],
                "booking_ms_before": before.get("booking_ms"), "chaos_log": evidence_logs(event="chaos.set")}
    res = run_drill(2, "Slow Appointment database", "booking_latency", inject=inject, traffic=traffic, target="appointment-service",
                    recover=lambda: direct("POST", "appointment", "/admin/chaos", json={"db_delay_ms": 0}), verify=verify, diagnose=diagnose)
    res["evidence"]["booking_ms_after"] = before.get("after_ms")
    return res


# ------------------------------------------------------------------ drill 3: wrong Azure OpenAI deployment (spec 7.11 #3)
def triage_calls():
    for s in ("mild headache since morning", "itchy rash on arm"):
        gw("POST", "/agents/tasks/triage", "nurse", json={"symptoms": s, "age": 30})
    gw("POST", "/agents/chat", "patient", json={"text": "I need a skin doctor tomorrow", "conversation_id": f"drill3-{time.time_ns()}"})


def drill3():
    original = {}

    def inject():
        for a in ("concierge", "triage"):
            original[a] = direct("GET", a, "/admin/config").json()["runtime"]["chat_deployment"]
            direct("POST", a, "/admin/config", json={"chat_deployment": "gpt-4o-mini-WRONG"})

    def verify():
        r = gw("POST", "/agents/chat", "patient", json={"text": "I need a skin doctor tomorrow", "conversation_id": f"drill3v-{time.time_ns()}"}).json()
        return r.get("status") == "ok" and bool(r.get("options"))

    def diagnose():
        r = gw("POST", "/agents/chat", "patient", json={"text": "I need a skin doctor tomorrow", "conversation_id": f"drill3d-{time.time_ns()}"}).json()
        return {"llm_errors": evidence_logs(event="llm.error"), "config_change": evidence_logs(event="config.changed"),
                "patient_sees": (r.get("text") or "")[:160]}
    return run_drill(3, "Wrong model deployment for the Concierge Agent", "agent_failures", inject=inject, traffic=triage_calls,
                     recover=lambda: [direct("POST", a, "/admin/config", json={"chat_deployment": d}) for a, d in original.items()], verify=verify,
                     diagnose=diagnose)


# ------------------------------------------------------------------ drill 4: expired / forged tokens (spec 7.11 #4)
ATTACKER = "203.0.113.50"  # documentation address range (RFC 5737), sent as X-Forwarded-For


def bad_tokens():
    import jwt
    from common.config import JWT_AUDIENCE, JWT_ISSUER, JWT_SECRET
    now = int(time.time())
    base = {"iss": JWT_ISSUER, "aud": JWT_AUDIENCE, "sub": "u-patient", "role": "patient", "pid": "P-1001", "iat": now - 7200}
    expired = jwt.encode({**base, "exp": now - 3600}, JWT_SECRET, algorithm="HS256")
    forged = jwt.encode({**base, "role": "administrator", "exp": now + 3600}, "attacker-key-0123456789abcdef0123456789", algorithm="HS256")
    return expired, forged


def drill4():
    sent = []

    def inject():
        expired, forged = bad_tokens()
        for i in range(20):
            tok = expired if i % 2 else forged
            r = httpx.get(f"{GW}/patient/patients/P-10{10 + i}", headers={"authorization": f"Bearer {tok}", "x-forwarded-for": ATTACKER}, timeout=10)
            sent.append(r.status_code)

    def verify():  # the source is now refused outright, and none of the 20 attempts returned data
        r = httpx.get(f"{GW}/patient/patients/P-1001", headers={"authorization": "Bearer x", "x-forwarded-for": ATTACKER}, timeout=10)
        return r.status_code == 403 and r.json().get("error", {}).get("code") == "SOURCE_BLOCKED" and all(c == 401 for c in sent)

    def diagnose():
        return {"responses": {str(c): sent.count(c) for c in set(sent)}, "data_returned": any(c == 200 for c in sent),
                "auth_failures": evidence_logs(event="access.denied"),
                "audit_entries": [{k: x.get(k) for k in ("action", "reason", "status", "source", "resource")}
                                  for x in gw("GET", "/ops/audit", params={"limit": 40}).json() if x.get("source") == ATTACKER][:5]}
    return run_drill(4, "Expired and forged tokens", "suspicious_access", inject=inject, traffic=lambda: None, target=ATTACKER,
                     recover=lambda: httpx.post(GW.replace("/api", "") + "/admin/blocklist", json={"source": ATTACKER, "minutes": 60},
                                                headers=H("sre"), timeout=10),
                     verify=verify, diagnose=diagnose)


ENVELOPE_KEYS = {"event_id", "event_type", "data"}


def drill5():
    def inject():
        for i in range(8):
            body = {"event_type": "AppointmentBooked", "data": "not-an-object", "id": f"bad-{i}"} if i % 2 else {"garbage": i, "schema": "unknown"}
            httpx.post(f"{DIRECT['broker']}/topics/appointment-events/raw", json=body, timeout=10)

    def recover():
        st = httpx.get(f"{DIRECT['broker']}/stats", timeout=10).json()["subscriptions"]
        for s in st:
            if s["dead_letter"]:
                dl = httpx.get(f"{DIRECT['broker']}/subscriptions/{s['topic']}/{s['subscription']}/deadletter", timeout=10).json()
                # well-formed envelopes (dead-lettered by a consumer bug, now fixed) are replayed; poison messages are purged
                valid = [m["id"] for m in dl if isinstance(m["body_shape"], list) and ENVELOPE_KEYS <= set(m["body_shape"])]
                if valid:
                    httpx.post(f"{DIRECT['broker']}/subscriptions/{s['topic']}/{s['subscription']}/deadletter/replay", json={"ids": valid}, timeout=10)
                say(f"  DLQ {s['topic']}/{s['subscription']}: {len(dl)} message(s), reason {dl[0].get('reason') if dl else '-'}; "
                    f"replayed {len(valid)} valid, purged {len(dl) - len(valid)} poison")
                httpx.post(f"{DIRECT['broker']}/subscriptions/{s['topic']}/{s['subscription']}/deadletter/purge", timeout=10)

    def verify():
        st = httpx.get(f"{DIRECT['broker']}/stats", timeout=10).json()["subscriptions"]
        return not any(s["dead_letter"] for s in st) and slots_ok()
    return run_drill(5, "Malformed events published to Service Bus", "dead_letter", inject=inject, traffic=lambda: None,
                     recover=recover, verify=verify, target="service-bus",
                     diagnose=lambda: {"dead_letter_logs": evidence_logs(event="event.dead_lettered"),
                                       "dlq": {f"{s['topic']}/{s['subscription']}": s["dead_letter"] for s in
                                               httpx.get(f"{DIRECT['broker']}/stats", timeout=10).json()["subscriptions"] if s["dead_letter"]}})


DRILLS = {"1": drill1, "2": drill2, "3": drill3, "4": drill4, "5": drill5}

if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    results = [DRILLS[k]() for k in (DRILLS if which == "all" else which.split(","))]
    print(json.dumps([{k: r[k] for k in ("scenario", "name", "mttd_s", "mttr_s", "passed")} for r in results], indent=2))
    sys.exit(0 if all(r["passed"] for r in results) else 1)
