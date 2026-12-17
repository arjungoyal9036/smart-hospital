"""Alert coverage (spec 7.7 / Phase 16 checkpoint: every alert fires and reaches the action group).
The five drills (scripts/drill.py) and the agent evaluation already trigger Service down, Booking latency,
Database pressure, Event backlog, Dead-letter messages, Suspicious access and Guardrail spike. This script
triggers the remaining rules one at a time, recovers each, then checks the collector's alert history for all
12 rules and their action-group notifications. Output: docs/evidence/alert-coverage.json

    python scripts/alert_coverage.py"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from drill import alerts, direct, gw, say, wait_alert  # noqa: E402

DIRECT_LAB = "http://127.0.0.1:8006"
SPEC_RULES = [  # spec 7.7 order: rule id, title
    ("service_down", "Service down"), ("high_failure_rate", "High failure rate"), ("booking_latency", "Booking latency"),
    ("dead_letter", "Dead-letter messages"), ("event_backlog", "Event backlog"), ("critical_lab_late", "Critical lab alert late"),
    ("container_instability", "Container instability"), ("db_pressure", "Database pressure"), ("llm_throttling", "LLM throttling"),
    ("guardrail_spike", "Guardrail spike"), ("suspicious_access", "Suspicious access"), ("token_budget", "Token or cost budget"),
]
RESULTS = {}


def exercise(rule, inject, traffic, recover, target=None):
    say(f"ALERT {rule}")
    t0 = time.time()
    inject()
    a = wait_alert(rule, t0, traffic, target)
    RESULTS[rule] = {"fired": bool(a), "seconds": round(time.time() - t0) if a else None, "target": a and a["target"], "detail": a and a["detail"]}
    say(f"  {'FIRED' if a else 'DID NOT FIRE'} {a['title'] + ' on ' + a['target'] + ' - ' + a['detail'] if a else ''}")
    recover()


def high_failure_rate():
    exercise("high_failure_rate", lambda: gw("POST", "/control/stop/pharmacy-service"),
             lambda: [gw("GET", "/pharmacy/queue", "pharmacist") for _ in range(6)],
             lambda: gw("POST", "/control/start/pharmacy-service"))


def critical_lab_late():
    order = {}

    def inject():
        httpx_post(f"{DIRECT_LAB}/admin/critical-target", {"seconds": 20})
        enc = gw("POST", "/emr/encounters", "doctor", json={"patient_id": "P-1007", "complaint": "Weakness (alert test)", "department": "general_medicine"}).json()
        o = gw("POST", f"/emr/encounters/{enc['id']}/orders", "doctor", json={"tests": ["K"]}).json()
        for _ in range(30):
            if any(x["id"] == o["id"] for x in gw("GET", "/lab/orders", "lab").json()):
                break
            time.sleep(1)
        gw("POST", f"/lab/orders/{o['id']}/results", "lab", json={"results": [{"test": "K", "value": 6.9}]})
        order["id"] = o["id"]

    def recover():  # the doctor acknowledges (late), and the target goes back to 15 minutes
        for a in gw("GET", "/lab/critical", "doctor").json():
            if a["order_id"] == order.get("id") and a["status"] != "acknowledged":
                gw("POST", f"/lab/critical/{a['id']}/ack", "doctor")
        httpx_post(f"{DIRECT_LAB}/admin/critical-target", {"seconds": 900})
    exercise("critical_lab_late", inject, lambda: None, recover)


def container_instability():
    def inject():  # the process crashes 4 times; the supervisor restarts it each time (like a crash-looping container)
        for _ in range(4):
            st = gw("GET", "/control/status").json()["processes"]
            pid = next(p for p in st if p["name"] == "bed-ward-service")["pid"]
            try:
                psutil.Process(pid).kill()
            except psutil.Error:
                pass
            time.sleep(6)
    exercise("container_instability", inject, lambda: None, lambda: None, target="bed-ward-service")


def llm_throttling():
    def set_rate(r):
        for a in ("triage", "concierge"):
            direct("POST", a, "/admin/config", json={"simulate_429_rate": r})

    def traffic():
        for s in ("mild headache", "itchy rash on arm", "sore throat"):
            gw("POST", "/agents/tasks/triage", "nurse", json={"symptoms": s, "age": 30})
    exercise("llm_throttling", lambda: set_rate(0.6), traffic, lambda: set_rate(0.0))


def token_budget():
    exercise("token_budget", lambda: gw("POST", "/ops/admin/token-budget", json={"daily_tokens": 1000}), lambda: None,
             lambda: gw("POST", "/ops/admin/token-budget", json={"daily_tokens": 400000}))


def httpx_post(url, body):
    import httpx
    from scenarios import H
    return httpx.post(url, json=body, headers=H("sre"), timeout=10)


def summary():
    hist = gw("GET", "/ops/alerts").json()
    today = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
    fired = {}
    for a in hist["alerts"]:
        if a["fired_at"] >= today:
            fired.setdefault(a["rule"], []).append(a)
    notified = {n["alert_id"] for n in hist["notifications"] if n["status"] == "sent"}
    rows = []
    for rule, title in SPEC_RULES:
        xs = sorted(fired.get(rule, []), key=lambda a: a["fired_at"])
        rows.append({"rule": rule, "title": title, "fired_today": len(xs), "first_fired": time.strftime("%H:%M:%S", time.localtime(xs[0]["fired_at"])) if xs else None,
                     "severity": xs[0]["severity"] if xs else None, "targets": sorted({a["target"] for a in xs})[:4],
                     "action_group_notified": any(a["id"] in notified for a in xs), "exercise": RESULTS.get(rule)})
    out = {"run_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "rules": rows, "all_fired": all(r["fired_today"] for r in rows)}
    (ROOT / "docs" / "evidence" / "alert-coverage.json").write_text(json.dumps(out, indent=2))
    for r in rows:
        print(f"{'OK ' if r['fired_today'] else 'MISSING'} Sev{r['severity'] or '-'} {r['title']:28} first {r['first_fired'] or '-':8} "
              f"x{r['fired_today']:<3} notified={r['action_group_notified']}")
    return out


if __name__ == "__main__":
    only = sys.argv[1:] or ["high_failure_rate", "critical_lab_late", "container_instability", "llm_throttling", "token_budget"]
    for name in only:
        if name != "summary":
            globals()[name]()
    res = summary()
    _ = alerts
    sys.exit(0 if res["all_fired"] else 1)
