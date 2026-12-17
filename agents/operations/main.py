"""Operations Agent (AG-7, autonomy L1 - advisory only).

Daily operations brief and surge warnings. Parallel fan-out over MCP tools (occupancy, waiting times,
stock alerts, metric queries); EVERY figure in the brief carries the query it came from. Also consumes
appointment, bed and stock events to keep a short rolling window for near-real-time surge detection;
AppointmentRescheduled/Cancelled feed a booking-churn figure used as a no-show risk signal (OPS-003)."""
from __future__ import annotations

import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from opentelemetry import context as otel_context

from agents import rag
from agents.shared.base import create_agent_app
from agents.shared.mcp_client import ToolError, call_tool
from common.db import Database, declarative_base, platform_tables

AGENT, SERVICE = "operations", "operations-agent"
Base = declarative_base()
_, ProcessedEvent, _, FailedWork = platform_tables(Base)
db = Database(SERVICE)
Base.metadata.create_all(db.engine)
WINDOW = {"checkins": deque(), "admissions": deque(), "stock": deque(), "cancellations": deque(), "noshows": deque(),
          "reschedules": deque()}
CHURN_WARN = 10  # reschedules + cancellations in the rolling 4 h window that suggest elevated no-show risk


def _push(k):
    def h(s, e):
        WINDOW[k].append(time.time())
    return h


def recent(k, minutes=60):
    q = WINDOW[k]
    while q and time.time() - q[0] > 3600 * 4:
        q.popleft()
    return sum(1 for t in q if time.time() - t < minutes * 60)


def handle(skill, inp, ctx):
    tok = ctx.token
    calls = {
        "occupancy": ("get_occupancy", {}),
        "waits": ("get_waiting_times", {}),
        "stock": ("get_stock_alerts", {}),
        "wait_hist": ("query_metrics", {"name": "sh.opd.wait_ms", "minutes": 120, "by": "department", "agg": "hist"}),
        "booked": ("query_metrics", {"name": "sh.appointments.booked", "minutes": 1440, "by": "channel", "agg": "sum"}),
        "lab_tat": ("query_metrics", {"name": "sh.lab.turnaround_ms", "minutes": 1440, "by": "test_group", "agg": "hist"}),
    }
    parent = otel_context.get_current()

    def run(item):
        token = otel_context.attach(parent)  # keep the fan-out inside this trace
        try:
            return item[0], call_tool(AGENT, item[1][0], item[1][1], tok)
        except ToolError as e:
            return item[0], {"error": e.code}
        finally:
            otel_context.detach(token)

    with ThreadPoolExecutor(max_workers=6) as ex:  # parallel fan-out (agent chain pattern)
        res = dict(ex.map(run, calls.items()))
    figures, warnings = [], []
    occ = res["occupancy"]
    if "error" not in occ:
        figures.append({"label": "Bed occupancy (all wards)", "value": f"{occ['ratio'] * 100:.0f}% ({occ['occupied']}/{occ['total_beds']})",
                        "source": occ.get("query")})
        for _wid, w in occ["wards"].items():
            figures.append({"label": f"Occupancy {w['ward']}", "value": f"{w['ratio'] * 100:.0f}%", "source": occ.get("query")})
            if w["ratio"] > 0.85:
                warnings.append({"rule": "OPS-001", "text": f"{w['ward']} at {w['ratio'] * 100:.0f}% occupancy (threshold 85%)."})
    waits = res["waits"]
    if "error" not in waits:
        figures += [{"label": "Appointments today", "value": waits["total_booked"], "source": waits["query"]},
                    {"label": "Patients waiting now", "value": waits["waiting_now"], "source": waits["query"]},
                    {"label": "Bookings tomorrow", "value": waits["tomorrow_booked"], "source": waits["query"]},
                    {"label": "Expected no-shows tomorrow", "value": f"{waits['expected_noshows_tomorrow']} "
                                                                    f"(rate {waits['historical_noshow_rate'] * 100:.0f}%)",
                     "source": waits["query"]}]
        for dep, d in waits["departments"].items():
            if d["waiting_now"] > 10 or d["max_wait_min"] > 45:
                warnings.append({"rule": "OPS-002", "text": f"{dep.replace('_', ' ').title()}: {d['waiting_now']} waiting, "
                                                            f"longest wait {d['max_wait_min']} min."})
        if waits["historical_noshow_rate"] > 0.2:
            warnings.append({"rule": "OPS-003", "text": f"No-show rate {waits['historical_noshow_rate'] * 100:.0f}% is above 20%."})
    wh = res["wait_hist"]
    if "error" not in wh:
        for dep, h in (wh.get("result") or {}).items():
            p95 = (h.get("p95") or 0) / 60000
            figures.append({"label": f"OPD wait p95 - {dep}", "value": f"{p95:.1f} min", "source": wh["query"]})
            if p95 > 45:
                warnings.append({"rule": "OPS-002", "text": f"{dep} p95 wait {p95:.0f} min exceeds 45 min."})
    bk = res["booked"]
    if "error" not in bk:
        figures.append({"label": "Bookings by channel (24 h)", "value": ", ".join(f"{k}: {v:.0f}" for k, v in (bk.get("result") or {}).items()) or "none",
                        "source": bk["query"]})
    st = res["stock"]
    if "error" not in st:
        figures.append({"label": "Drugs at/below reorder level", "value": len(st["items"]), "source": st["query"]})
        if st["items"]:
            warnings.append({"rule": "OPS-004", "text": "Reorder today: " + ", ".join(f"{i['name']} ({i['stock']})" for i in st["items"][:5])})
    checkins = recent("checkins", 30)
    figures.append({"label": "Check-ins in the last 30 min (event stream)", "value": checkins,
                    "source": "operations-agent subscription appointment-events/PatientCheckedIn"})
    if checkins >= 15:
        warnings.append({"rule": "OPS-002", "text": f"Morning surge: {checkins} check-ins in 30 minutes."})
    resched, cancelled = recent("reschedules", 240), recent("cancellations", 240)
    figures.append({"label": "Reschedules / cancellations in the last 4 h (event stream)", "value": f"{resched} / {cancelled}",
                    "source": "operations-agent subscription appointment-events/AppointmentRescheduled,AppointmentCancelled"})
    if resched + cancelled >= CHURN_WARN:
        warnings.append({"rule": "OPS-003", "text": f"Booking churn: {resched} reschedules and {cancelled} cancellations in 4 h - "
                                                    "elevated no-show risk; confirm reminders are going out."})
    recs = []
    for w in warnings:
        src = rag.cite(w["rule"])
        if src and src["text"] not in [r["text"] for r in recs]:
            recs.append({"rule": w["rule"], "text": src["text"], "source": src["id"]})
    surge = bool(warnings and any(w["rule"] in ("OPS-001", "OPS-002") for w in warnings))
    text = ("SURGE WARNING. " if surge else "Operations brief. ") + \
        f"{len(figures)} figures, {len(warnings)} warning(s). Advisory only - decisions stay with the administrator."
    return {"status": "ok", "surge": surge, "figures": figures, "warnings": warnings, "recommendations": recs, "text": text}


app = create_agent_app(AGENT, SERVICE, "Daily operations brief and surge warnings; every figure traces to a query.",
                       [{"id": "ops_brief", "name": "Operations brief", "description": "Parallel fan-out over metrics and services"}],
                       handle, db=db, ProcessedEvent=ProcessedEvent, FailedWork=FailedWork,
                       consumers={"appointment-events": {"PatientCheckedIn": _push("checkins"), "AppointmentCancelled": _push("cancellations"),
                                                         "AppointmentRescheduled": _push("reschedules"),
                                                         "AppointmentNoShow": _push("noshows")},
                                  "bed-events": {"PatientAdmitted": _push("admissions")},
                                  "pharmacy-events": {"StockBelowReorderLevel": _push("stock")}},
                       autonomy="L1 (advisory)")
