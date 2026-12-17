"""Local Azure Service Bus emulator (development only - Azure uses the real namespace).

Topics fan out to subscriptions using the event_type filters in events/topology.json. Receivers use
peek-lock: receive -> complete | abandon | deadletter. A message whose delivery count reaches
max_delivery_count is moved to the subscription's dead-letter queue (like Service Bus). Exposes stats
(active, dead-letter, oldest message age) that the collector turns into messaging metrics, and
dead-letter inspection / replay for the runbook.

When deployed to Azure as the `broker` container app (useServiceBus=false) there are no Service Bus
platform metrics, so the broker publishes its own gauges every BROKER_METRICS_INTERVAL_S (default 30 s)
through common.telemetry (Application Insights customMetrics / AppMetrics, and the local collector):
  sh.broker.active_messages, sh.broker.oldest_age_s, sh.broker.dead_letters   dims: topic, subscription
They drive the broker-mode alerts sh-event-backlog-critical and sh-dead-letter-aged (infra/monitoring/alerts.bicep)."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException

ROOT = Path(__file__).resolve().parents[2]
TOPO = json.loads((ROOT / "events" / "topology.json").read_text())
MAX_DELIVERY = TOPO.get("max_delivery_count", 5)
LOCK_S = TOPO.get("lock_duration_seconds", 30)
from common.config import DATA_DIR as DATA  # noqa: E402  (SH_DATA_DIR; /tmp/sh-data in containers)
from common import telemetry  # noqa: E402

DATA.mkdir(exist_ok=True)
METRICS_INTERVAL_S = float(os.getenv("BROKER_METRICS_INTERVAL_S", "30"))
_stop = threading.Event()


def _metrics_loop():
    """Publish per-subscription gauges (best effort: telemetry problems never affect message handling)."""
    while not _stop.wait(METRICS_INTERVAL_S):
        try:
            for s in _subscription_stats():
                dims = {"topic": s["topic"], "subscription": s["subscription"]}
                telemetry.gauge("sh.broker.active_messages", s["active"], **dims)
                telemetry.gauge("sh.broker.oldest_age_s", s["oldest_age_s"], **dims)
                telemetry.gauge("sh.broker.dead_letters", s["dead_letter"], **dims)
        except Exception as exc:  # pragma: no cover - keep the loop alive
            print(json.dumps({"level": "WARNING", "service": "broker", "event": "broker.metrics_failed", "error": str(exc)}))


@asynccontextmanager
async def _lifespan(_app):
    telemetry.setup_telemetry(os.getenv("SERVICE_NAME") or "broker")
    t = threading.Thread(target=_metrics_loop, daemon=True, name="broker-metrics")
    t.start()
    yield
    _stop.set()


app = FastAPI(title="Local Service Bus emulator", version="1.0.0", lifespan=_lifespan)
_lock = threading.Lock()
_db = sqlite3.connect(DATA / "broker.db", check_same_thread=False, isolation_level=None)
_db.execute("PRAGMA journal_mode=WAL")
_db.executescript("""
CREATE TABLE IF NOT EXISTS messages(
  id TEXT PRIMARY KEY, topic TEXT, sub TEXT, message_id TEXT, body TEXT, event_type TEXT,
  enqueued REAL, delivery_count INTEGER DEFAULT 0, locked_until REAL DEFAULT 0, lock_token TEXT,
  state TEXT DEFAULT 'active', dl_reason TEXT, dl_description TEXT, available_at REAL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_sub ON messages(topic, sub, state, available_at);
CREATE TABLE IF NOT EXISTS counters(name TEXT PRIMARY KEY, n INTEGER);
""")


def _bump(name: str, n: int = 1):
    _db.execute("INSERT INTO counters(name,n) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET n=n+?", (name, n, n))


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/topics/{topic}/messages")
def send(topic: str, msg: dict):
    cfg = TOPO["topics"].get(topic)
    if cfg is None:
        raise HTTPException(404, "topic not found")
    body = msg.get("body")
    etype = (msg.get("application_properties") or {}).get("event_type") or (body or {}).get("event_type")
    now = time.time()
    n = 0
    with _lock:
        # duplicate detection on message_id (Service Bus duplicate detection window)
        if msg.get("message_id") and _db.execute("SELECT 1 FROM messages WHERE topic=? AND message_id=? LIMIT 1",
                                                 (topic, msg["message_id"])).fetchone():
            return {"fanout": 0, "duplicate": True}
        for sub, types in cfg["subscriptions"].items():
            # malformed messages (no event_type) are delivered to all subs so consumers dead-letter them
            if etype is None or etype in types:
                _db.execute("INSERT INTO messages(id,topic,sub,message_id,body,event_type,enqueued) VALUES(?,?,?,?,?,?,?)",
                            (uuid.uuid4().hex, topic, sub, msg.get("message_id"), json.dumps(body), etype, now))
                n += 1
        _bump(f"in:{topic}:{etype}")
    return {"fanout": n}


@app.post("/subscriptions/{topic}/{sub}/receive")
def receive(topic: str, sub: str, max: int = 10):
    now = time.time()
    out = []
    with _lock:
        rows = _db.execute(
            "SELECT id,message_id,body,delivery_count,enqueued,event_type FROM messages WHERE topic=? AND sub=? "
            "AND state='active' AND locked_until<? AND available_at<=? ORDER BY enqueued LIMIT ?",
            (topic, sub, now, now, max)).fetchall()
        for rid, mid, body, dc, enq, et in rows:
            dc += 1
            if dc > MAX_DELIVERY:
                _db.execute("UPDATE messages SET state='deadletter', dl_reason='MaxDeliveryCountExceeded' WHERE id=?", (rid,))
                _bump(f"dl:{topic}:{sub}")
                continue
            tok = uuid.uuid4().hex
            _db.execute("UPDATE messages SET delivery_count=?, locked_until=?, lock_token=? WHERE id=?",
                        (dc, now + LOCK_S, tok, rid))
            out.append({"lock_token": tok, "message_id": mid, "body": json.loads(body), "delivery_count": dc,
                        "enqueued_at": enq, "application_properties": {"event_type": et}})
    return out


def _by_token(tok):
    row = _db.execute("SELECT id, topic, sub, delivery_count FROM messages WHERE lock_token=? AND state='active'",
                      (tok,)).fetchone()
    if not row:
        raise HTTPException(410, "lock lost")
    return row


@app.post("/locks/{tok}/complete")
def complete(tok: str):
    with _lock:
        rid, topic, sub, _ = _by_token(tok)
        _db.execute("DELETE FROM messages WHERE id=?", (rid,))
        _bump(f"out:{topic}:{sub}")
    return {"ok": True}


@app.post("/locks/{tok}/abandon")
def abandon(tok: str):
    with _lock:
        rid, topic, sub, dc = _by_token(tok)
        # exponential redelivery backoff: 0.5s, 1s, 2s, 4s ...
        _db.execute("UPDATE messages SET locked_until=0, lock_token=NULL, available_at=? WHERE id=?",
                    (time.time() + 0.5 * (2 ** max(dc - 1, 0)), rid))
    return {"ok": True}


@app.post("/locks/{tok}/deadletter")
def deadletter(tok: str, body: dict | None = None):
    body = body or {}
    with _lock:
        rid, topic, sub, _ = _by_token(tok)
        _db.execute("UPDATE messages SET state='deadletter', dl_reason=?, dl_description=? WHERE id=?",
                    (body.get("reason"), body.get("description"), rid))
        _bump(f"dl:{topic}:{sub}")
    return {"ok": True}


def _subscription_stats() -> list[dict]:
    now = time.time()
    subs = []
    with _lock:
        for topic, cfg in TOPO["topics"].items():
            for sub in cfg["subscriptions"]:
                active, oldest = _db.execute(
                    "SELECT COUNT(*), MIN(enqueued) FROM messages WHERE topic=? AND sub=? AND state='active'",
                    (topic, sub)).fetchone()
                dead, dl_oldest = _db.execute(
                    "SELECT COUNT(*), MIN(enqueued) FROM messages WHERE topic=? AND sub=? AND state='deadletter'",
                    (topic, sub)).fetchone()
                subs.append({"topic": topic, "subscription": sub, "active": active, "dead_letter": dead,
                             "oldest_age_s": round(now - oldest, 1) if oldest else 0,
                             "oldest_dead_letter_age_s": round(now - dl_oldest, 1) if dl_oldest else 0})
    return subs


@app.get("/stats")
def stats():
    subs = _subscription_stats()
    with _lock:
        counters = dict(_db.execute("SELECT name, n FROM counters").fetchall())
    return {"subscriptions": subs, "counters": counters, "ts": time.time()}


@app.get("/subscriptions/{topic}/{sub}/deadletter")
def list_deadletter(topic: str, sub: str):
    rows = _db.execute("SELECT id, message_id, event_type, dl_reason, dl_description, enqueued, delivery_count, body "
                       "FROM messages WHERE topic=? AND sub=? AND state='deadletter' ORDER BY enqueued DESC LIMIT 50",
                       (topic, sub)).fetchall()
    out = []
    for r in rows:
        try:
            b = json.loads(r[7])
            shape = sorted(b.keys()) if isinstance(b, dict) else type(b).__name__
        except Exception:
            shape = "unparseable"
        # body is not returned (may hold references); only its shape for diagnosis
        out.append({"id": r[0], "message_id": r[1], "event_type": r[2], "reason": r[3], "description": r[4],
                    "enqueued": r[5], "delivery_count": r[6], "body_shape": shape})
    return out


@app.post("/subscriptions/{topic}/{sub}/deadletter/replay")
def replay(topic: str, sub: str, body: dict | None = None):
    """Replay dead-lettered messages (all, or the given ids) back to the active queue."""
    ids = (body or {}).get("ids")
    with _lock:
        if ids:
            q = f"UPDATE messages SET state='active', delivery_count=0, locked_until=0, available_at=0 WHERE topic=? AND sub=? AND state='deadletter' AND id IN ({','.join('?' * len(ids))})"
            cur = _db.execute(q, (topic, sub, *ids))
        else:
            cur = _db.execute("UPDATE messages SET state='active', delivery_count=0, locked_until=0, available_at=0 "
                              "WHERE topic=? AND sub=? AND state='deadletter'", (topic, sub))
    return {"replayed": cur.rowcount}


@app.post("/subscriptions/{topic}/{sub}/deadletter/purge")
def purge(topic: str, sub: str):
    with _lock:
        cur = _db.execute("DELETE FROM messages WHERE topic=? AND sub=? AND state='deadletter'", (topic, sub))
    return {"purged": cur.rowcount}


@app.post("/topics/{topic}/raw")
def send_raw(topic: str, body: dict):
    """Drill 5: publish a malformed message (bypasses the envelope) to a topic."""
    cfg = TOPO["topics"].get(topic)
    if cfg is None:
        raise HTTPException(404, "topic not found")
    now = time.time()
    with _lock:
        for sub in cfg["subscriptions"]:
            _db.execute("INSERT INTO messages(id,topic,sub,message_id,body,event_type,enqueued) VALUES(?,?,?,?,?,?,?)",
                        (uuid.uuid4().hex, topic, sub, uuid.uuid4().hex, json.dumps(body), body.get("event_type"), now))
    return {"fanout": len(cfg["subscriptions"])}
