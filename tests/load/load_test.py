"""Load test (no extra dependencies): N concurrent virtual users run a realistic mix through the gateway for
a fixed time - patients searching and booking slots, reception check-ins, doctors reading worklists,
lab/pharmacy queues, and Concierge Agent chats - then results are compared with the SLOs in monitoring/slo.md.

    python tests/load/load_test.py --users 30 --seconds 90
    python tests/load/load_test.py --users 200 --seconds 600 --think 1 3 --kill 300     # spec 10.1 + T8
--kill N restarts appointment-service N seconds into the run (T8: kill a replica during the booking load test) and
reports the errors seen around the restart. (Locust users: tests/load/locustfile.py has the same mix.)
Output: docs/evidence/load-test.json"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import time
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
GW = "http://127.0.0.1:8000/api"  # 127.0.0.1 avoids the Windows IPv6 localhost delay
DEPTS = ["general_medicine", "cardiology", "dermatology", "orthopaedics", "paediatrics", "ent"]
STATS = defaultdict(list)  # op -> [(ms, status, t)]
THINK = (0.2, 0.8)
KILL = {}


async def login(c, user):
    r = await c.post(f"{GW}/identity/auth/login", json={"username": user, "password": "CityCare@2026"})
    return {"authorization": "Bearer " + r.json()["access_token"]}


async def timed(c, op, method, url, **kw):
    t = time.perf_counter()
    try:
        r = await c.request(method, GW + url, **kw)
        code = r.status_code
    except httpx.HTTPError:
        r, code = None, 599
    STATS[op].append(((time.perf_counter() - t) * 1000, code, time.time()))
    return r


async def user_loop(c, H, end, uid):
    rnd = random.Random(uid)
    day = (date.today() + timedelta(days=rnd.randint(2, 12))).isoformat()
    while time.time() < end:
        roll = rnd.random()
        if roll < 0.35:  # patient searches and books
            dep = rnd.choice(DEPTS)
            r = await timed(c, "GET slots", "GET", "/appointment/slots", params={"department": dep, "date": day}, headers=H["reception"])
            if r is not None and r.status_code == 200 and r.json():
                s = rnd.choice(r.json())
                await timed(c, "POST appointments (book)", "POST", "/appointment/appointments",
                            json={"patient_id": f"P-{rnd.randint(1003, 1040)}", "slot_id": s["slot_id"], "channel": "portal"}, headers=H["reception"])
        elif roll < 0.5:
            await timed(c, "GET patient", "GET", f"/patient/patients/P-{rnd.randint(1001, 1040)}", headers=H["doctor"])
        elif roll < 0.62:
            await timed(c, "GET worklist", "GET", "/emr/encounters", params={"status": "open", "mine": True}, headers=H["doctor"])
        elif roll < 0.72:
            await timed(c, "GET lab orders", "GET", "/lab/orders", headers=H["lab"])
        elif roll < 0.8:
            await timed(c, "GET pharmacy queue", "GET", "/pharmacy/queue", headers=H["pharmacist"])
        elif roll < 0.88:
            await timed(c, "GET wards", "GET", "/bed-ward/wards", headers=H["nurse"])
        elif roll < 0.95:
            await timed(c, "GET invoices", "GET", "/billing/invoices", headers=H["billing"])
        else:
            await timed(c, "POST agent chat (FAQ)", "POST", "/agents/chat", json={"text": rnd.choice(["What are the visiting hours?", "Where can I park?"]),
                                                                                  "conversation_id": f"load-{uid}"}, headers=H["patient"])
        await asyncio.sleep(rnd.uniform(*THINK))  # think time


def pct(v, p):
    v = sorted(v)
    return round(v[min(len(v) - 1, int(p / 100 * len(v)))], 1) if v else None


async def killer(c, sre, at):
    await asyncio.sleep(at)
    KILL["at"] = time.time()
    await c.post(f"{GW}/control/restart/appointment-service", headers=sre)
    for _ in range(60):
        await asyncio.sleep(1)
        st = (await c.get(f"{GW}/control/status", headers=sre)).json()["processes"]
        if next(p for p in st if p["name"] == "appointment-service")["healthy"]:
            break
    KILL["healthy_after_s"] = round(time.time() - KILL["at"], 1)


async def main(users, seconds, kill_at=None):
    limits = httpx.Limits(max_connections=users * 2)
    async with httpx.AsyncClient(timeout=30, limits=limits) as c:
        H = {u: await login(c, u) for u in ("reception", "doctor", "lab", "pharmacist", "nurse", "billing", "patient", "sre")}
        t0 = time.time()
        tasks = [user_loop(c, H, t0 + seconds, i) for i in range(users)]
        if kill_at:
            tasks.append(killer(c, H["sre"], kill_at))
        await asyncio.gather(*tasks)
        dur = time.time() - t0
    ops = {}
    for op, xs in sorted(STATS.items()):
        ms = [x[0] for x in xs]
        ops[op] = {"requests": len(xs), "rps": round(len(xs) / dur, 2), "p50_ms": pct(ms, 50), "p95_ms": pct(ms, 95), "p99_ms": pct(ms, 99),
                   "server_errors": sum(1 for x in xs if x[1] >= 500), "conflicts_409": sum(1 for x in xs if x[1] == 409),
                   "other_4xx": sum(1 for x in xs if 400 <= x[1] < 500 and x[1] != 409)}
    allx = [x for xs in STATS.values() for x in xs]
    book = [x for x in STATS["POST appointments (book)"]]
    slo = [
        {"slo": "Booking API p95 < 800 ms", "target": 800, "measured": pct([x[0] for x in book], 95), "met": (pct([x[0] for x in book], 95) or 0) < 800},
        {"slo": "Booking requests non-5xx >= 99 %", "target": 0.99, "measured": round(1 - sum(1 for x in book if x[1] >= 500) / max(1, len(book)), 4),
         "met": 1 - sum(1 for x in book if x[1] >= 500) / max(1, len(book)) >= 0.99},
        {"slo": "All requests non-5xx >= 99.5 %", "target": 0.995, "measured": round(1 - sum(1 for x in allx if x[1] >= 500) / max(1, len(allx)), 4),
         "met": 1 - sum(1 for x in allx if x[1] >= 500) / max(1, len(allx)) >= 0.995},
        {"slo": "Read APIs p95 < 500 ms", "target": 500, "measured": pct([x[0] for op, xs in STATS.items() if op.startswith("GET") for x in xs], 95),
         "met": (pct([x[0] for op, xs in STATS.items() if op.startswith("GET") for x in xs], 95) or 0) < 500},
    ]
    res = {"users": users, "seconds": round(dur), "total_requests": len(allx), "throughput_rps": round(len(allx) / dur, 1),
           "overall_p50_ms": pct([x[0] for x in allx], 50), "overall_p95_ms": pct([x[0] for x in allx], 95), "operations": ops, "slo": slo,
           "think_time_s": list(THINK), "note": "409s on booking are expected: virtual users race for the same free slots (double-booking protection)."}
    if KILL:
        win = [x for xs in STATS.values() for x in xs if KILL["at"] - 1 <= x[2] <= KILL["at"] + KILL.get("healthy_after_s", 30) + 5]
        appt = [x for op, xs in STATS.items() if "appointment" in op.lower() or "slots" in op.lower() or "book" in op.lower() for x in xs
                if KILL["at"] - 1 <= x[2] <= KILL["at"] + KILL.get("healthy_after_s", 30) + 5]
        res["t8_restart"] = {"kill_at_s": kill_at, "healthy_after_s": KILL.get("healthy_after_s"), "requests_in_window": len(win),
                             "errors_in_window": sum(1 for x in win if x[1] >= 500), "appointment_requests_in_window": len(appt),
                             "appointment_errors_in_window": sum(1 for x in appt if x[1] >= 500),
                             "other_services_errors_in_window": sum(1 for x in win if x[1] >= 500) - sum(1 for x in appt if x[1] >= 500)}
    out = ROOT / "docs" / "evidence"
    out.mkdir(parents=True, exist_ok=True)
    (out / "load-test.json").write_text(json.dumps(res, indent=2))
    print(f"{users} users, {round(dur)} s, {len(allx)} requests, {res['throughput_rps']} req/s, p95 {res['overall_p95_ms']} ms")
    print(f"{'operation':28} {'n':>6} {'p50':>7} {'p95':>7} {'5xx':>5} {'409':>5}")
    for op, o in ops.items():
        print(f"{op:28} {o['requests']:>6} {o['p50_ms']:>7} {o['p95_ms']:>7} {o['server_errors']:>5} {o['conflicts_409']:>5}")
    for s in slo:
        print(f"{'MET ' if s['met'] else 'MISS'} {s['slo']}: {s['measured']}")
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--users", type=int, default=30)
    ap.add_argument("--seconds", type=int, default=90)
    ap.add_argument("--think", type=float, nargs=2, default=[0.2, 0.8], metavar=("MIN", "MAX"))
    ap.add_argument("--kill", type=int, default=None, help="restart appointment-service after N seconds (T8)")
    a = ap.parse_args()
    THINK = tuple(a.think)
    asyncio.run(main(a.users, a.seconds, a.kill))
    _ = statistics
