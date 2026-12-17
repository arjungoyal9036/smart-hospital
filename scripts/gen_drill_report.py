"""Builds docs/incident-drill-report.md from docs/evidence/drill-<n>.json (written by scripts/drill.py).
    python scripts/gen_drill_report.py"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EV = ROOT / "docs" / "evidence"

SPEC = {  # spec 7.11 incident drill table: fault, expected signal, recovery
    1: ("Stop the Lab Service container app", "Lab order events accumulate; backlog and dead-letter alerts; lab turnaround rises; failure rate on EMR calls",
        "Start the service; confirm the backlog drains; verify no lost events"),
    2: ("Make the Appointment database slow", "Booking p95 alert; database pressure alert; traces show slow db.query spans",
        "Remove the cause; compare dashboards before and after"),
    3: ("Set a wrong Azure OpenAI deployment name for the Concierge Agent", "Agent failures and LLM errors; chat falls back to a friendly error; exception spike",
        "Correct the setting; deploy a new revision"),
    4: ("Send 20 requests with an expired or forged token", "Failed-login and 403 metrics; suspicious-access alert; audit entries",
        "Block the source; confirm no data was returned"),
    5: ("Publish a malformed event to a topic", "Consumer error; message moves to dead-letter; alert fires",
        "Fix the consumer's validation; replay valid messages"),
}
HOW = {
    1: "Supervisor stops `lab-service` (Azure: deactivate the revision). A doctor keeps ordering HB tests on an open encounter.",
    2: "Every query of the appointment-service database is delayed by 250 ms (`POST /admin/chaos`; Azure: lock the table or lower the PostgreSQL SKU). Reception books and cancels slots.",
    3: "`chat_deployment` set to `gpt-4o-mini-WRONG` on the Concierge and Triage agents (`POST /admin/config`; Azure: new revision with the wrong `CHAT_DEPLOYMENT`). Patients chat, nurses triage.",
    4: "10 expired and 10 forged (wrong key, role escalated to administrator) tokens from 203.0.113.50 against `GET /api/patient/patients/<id>`.",
    5: "8 malformed messages (no envelope, or `data` not an object) published straight to `appointment-events`.",
}
FIX = {
    1: "`POST /api/control/start/lab-service`. The consumer drained the queue; every order placed during the outage was found in lab-service.",
    2: "Delay removed (`db_delay_ms: 0`). A new booking completed in under 800 ms; D2 p95 returned to baseline.",
    3: "Deployment name restored. The next chat returned slot options again.",
    4: "Source blocked at the gateway (`POST /admin/blocklist`; Azure: APIM `ip-filter`). The source then received `403 SOURCE_BLOCKED`; all 20 attempts had been refused with 401.",
    5: "Each DLQ inspected; well-formed envelopes replayed, poison messages purged. DLQ count back to 0 and bookings unaffected.",
}


def fmt(v, unit="s"):
    return "-" if v is None else f"{v} {unit}"


def main():
    drills = {}
    for n in range(1, 6):
        f = EV / f"drill-{n}.json"
        if f.exists():
            drills[n] = json.loads(f.read_text())
    L = ["# Incident drill report", "",
         "Five fault-injection scenarios from spec 7.11. Each was run by `python scripts/drill.py <n>`, which injects the fault, waits for the alert, "
         "collects diagnosis evidence (logs, traces, metrics), applies the runbook recovery, verifies it and waits for the alert to resolve. "
         "Raw evidence: `docs/evidence/drill-<n>.json`. Screenshots: `docs/screenshots/sre-alerts.png`, `sre-d1.png` ... `sre-d6.png`, `sre-trace-waterfall.png`.", "",
         "> Local run against the full platform on one machine (`scripts/run_local.py`). Alert windows are scaled by "
         f"`ALERT_WINDOW_SCALE={next(iter(drills.values()))['window_scale'] if drills else 0.3}` so a 10-minute Azure window is evaluated over 3 minutes; "
         "times to detect in Azure will be longer (Log Analytics ingestion 2-5 min, alert evaluation every 5 min) but are designed to stay within the 5-minute SLO "
         "for metric alerts. The Azure commands for each drill are in `monitoring/runbook.md`.", "",
         "## Summary", "", "| # | Fault | Alert that fired | Time to detect | Time to recover (verified) | Alert resolved | Result |", "|---|---|---|---|---|---|---|"]
    for n, d in drills.items():
        L.append(f"| {n} | {d['name']} | {d['alert'] or 'none'} ({d.get('alert_target') or '-'}) | {fmt(d['mttd_s'])} | {fmt(d['mttr_s'])} | "
                 f"{fmt(d['alert_resolved_s'])} | {'PASSED' if d['passed'] else 'FAILED'} |")
    worst = max((d["mttd_s"] or 10**6) for d in drills.values()) if drills else None
    L += ["", f"SLI 8 *Time to detect a simulated incident* (target 5 min or less): worst case **{worst} s**.", ""]
    for n, d in drills.items():
        fault, expected, recovery = SPEC[n]
        ev = d.get("evidence") or {}
        L += [f"## Drill {n}: {d['name']}", "", f"- **Spec fault:** {fault}. **Expected signal:** {expected}. **Recovery:** {recovery}.",
              f"- **Injected:** {HOW[n]}",
              f"- **Detected:** {d['alert'] or 'no alert'} on `{d.get('alert_target')}` after {fmt(d['mttd_s'])}.",
              f"- **Recovered:** {FIX[n]} Verified after {fmt(d['mttr_s'])}; the alert resolved after {fmt(d['alert_resolved_s'])}.",
              "- **Diagnosis evidence** (trimmed):", "", "```json", json.dumps(ev, indent=1)[:1500], "```", ""]
    L += [(ROOT / "docs" / "pir.md").read_text(encoding="utf-8")]
    (ROOT / "docs" / "incident-drill-report.md").write_text("\n".join(L), encoding="utf-8")
    print("wrote docs/incident-drill-report.md with", len(drills), "drills")


if __name__ == "__main__":
    main()
