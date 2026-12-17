"""Event-driven integration (spec 4.2, 4.3, Phase 8).

* `publish(session, ...)` writes the event envelope into the service's outbox table in the SAME
  transaction as the business change (outbox pattern).
* `OutboxRelay` publishes pending rows to the bus and marks them sent (event.publish span).
* `Consumer` receives with peek-lock semantics, validates the envelope, skips duplicates (idempotent
  consumer), continues the producer's trace (event.consume span), completes, abandons (retry with
  backoff by redelivery) or dead-letters poison messages.
* Two bus implementations: the local broker (platform/broker, Service Bus emulator) and Azure Service Bus
  (managed identity) selected by EVENT_BUS.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from opentelemetry import trace

from . import telemetry
from .config import EVENT_BUS, ROOT, env, url_for
from .context import correlation_id_var, get_correlation_id, set_correlation_id
from .logging import log
from .privacy import patient_ref

TOPOLOGY = json.loads((ROOT / "events" / "topology.json").read_text())
EVENT_TOPIC = {}
for _topic, _cfg in TOPOLOGY["topics"].items():
    for _sub, _types in _cfg["subscriptions"].items():
        for _t in _types:
            EVENT_TOPIC.setdefault(_t, _topic)
REQUIRED_FIELDS = ("event_id", "event_type", "event_version", "occurred_at", "producer", "correlation_id", "data")


def make_envelope(event_type: str, data: dict, producer: str, patient_id: str | None = None,
                  version: int = 1) -> dict:
    return {
        "event_id": uuid.uuid4().hex,
        "event_type": event_type,
        "event_version": version,
        "occurred_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "producer": producer,
        "correlation_id": get_correlation_id(),
        "traceparent": telemetry.current_traceparent(),
        "patient_ref": patient_ref(patient_id),
        "data": data,
    }


def publish(session, Outbox, event_type: str, data: dict, patient_id: str | None = None, version: int = 1) -> dict:
    """Add the event to the outbox inside the caller's transaction. No clinical free text in `data`."""
    env_ = make_envelope(event_type, data, telemetry.SERVICE_NAME, patient_id, version)
    session.add(Outbox(event_id=env_["event_id"], topic=EVENT_TOPIC.get(event_type, "misc-events"),
                       event_type=event_type, payload=env_, status="pending"))
    return env_


# ------------------------------------------------------------------------------------------ bus clients
class LocalBus:
    def __init__(self):
        self.client = httpx.Client(timeout=5.0)

    @property
    def url(self) -> str:
        return url_for("broker")

    def send(self, topic: str, envelope: dict) -> None:
        r = self.client.post(f"{self.url}/topics/{topic}/messages", json={
            "message_id": envelope["event_id"], "body": envelope,
            "application_properties": {"event_type": envelope.get("event_type")}})
        r.raise_for_status()

    def receive(self, topic: str, sub: str, max_messages: int = 10) -> list[dict]:
        r = self.client.post(f"{self.url}/subscriptions/{topic}/{sub}/receive", params={"max": max_messages})
        r.raise_for_status()
        return r.json()

    def complete(self, msg: dict) -> None:
        self.client.post(f"{self.url}/locks/{msg['lock_token']}/complete")

    def abandon(self, msg: dict) -> None:
        self.client.post(f"{self.url}/locks/{msg['lock_token']}/abandon")

    def dead_letter(self, msg: dict, reason: str, description: str = "") -> None:
        self.client.post(f"{self.url}/locks/{msg['lock_token']}/deadletter",
                         json={"reason": reason, "description": description})


class AzureServiceBus:  # pragma: no cover - exercised only in Azure
    """Azure Service Bus with managed identity (DefaultAzureCredential uses AZURE_CLIENT_ID)."""

    def __init__(self):
        from azure.identity import DefaultAzureCredential
        from azure.servicebus import ServiceBusClient
        self.sb = ServiceBusClient(env("SERVICEBUS_NAMESPACE"), DefaultAzureCredential())
        self._receivers = {}
        self._pending = {}

    def send(self, topic, envelope):
        from azure.servicebus import ServiceBusMessage
        with self.sb.get_topic_sender(topic) as s:
            s.send_messages(ServiceBusMessage(json.dumps(envelope), message_id=envelope["event_id"],
                                              application_properties={"event_type": envelope["event_type"]}))

    def receive(self, topic, sub, max_messages=10):
        key = (topic, sub)
        if key not in self._receivers:
            self._receivers[key] = self.sb.get_subscription_receiver(topic, sub)
        rec = self._receivers[key]
        out = []
        for m in rec.receive_messages(max_message_count=max_messages, max_wait_time=2):
            token = uuid.uuid4().hex
            self._pending[token] = (rec, m)
            body = b"".join(m.body) if not isinstance(m.body, (bytes, str)) else m.body
            out.append({"lock_token": token, "message_id": m.message_id, "body": json.loads(body),
                        "delivery_count": m.delivery_count})
        return out

    def complete(self, msg):
        rec, m = self._pending.pop(msg["lock_token"])
        rec.complete_message(m)

    def abandon(self, msg):
        rec, m = self._pending.pop(msg["lock_token"])
        rec.abandon_message(m)

    def dead_letter(self, msg, reason, description=""):
        rec, m = self._pending.pop(msg["lock_token"])
        rec.dead_letter_message(m, reason=reason, error_description=description)


_bus = None


def bus():
    global _bus
    if _bus is None:
        _bus = AzureServiceBus() if EVENT_BUS == "servicebus" else LocalBus()
    return _bus


# ------------------------------------------------------------------------------------------ outbox relay
class OutboxRelay(threading.Thread):
    def __init__(self, db, Outbox, interval: float = 0.4):
        super().__init__(daemon=True, name="outbox-relay")
        self.db, self.Outbox, self.interval = db, Outbox, interval

    def run(self) -> None:
        while True:
            try:
                self.relay_once()
            except Exception as exc:
                log("outbox.relay_error", "ERROR", error_code="EVENT_PUBLISH_FAILED", exception=type(exc).__name__)
            time.sleep(self.interval)

    def relay_once(self) -> int:
        sent = 0
        with self.db.session() as s:
            rows = (s.query(self.Outbox).filter(self.Outbox.status == "pending")
                    .order_by(self.Outbox.created_at).limit(50).all())
            telemetry.gauge("sh.outbox.pending", len(rows), service=telemetry.SERVICE_NAME)
            for row in rows:
                envl = row.payload
                parent = telemetry.context_from_traceparent(envl.get("traceparent"))
                token = correlation_id_var.set(envl.get("correlation_id"))
                try:
                    with telemetry.tracer.start_as_current_span(
                            "event.publish", context=parent,
                            kind=trace.SpanKind.PRODUCER,
                            attributes={"event_type": row.event_type, "event_id": row.event_id,
                                        "messaging.destination": row.topic}) as sp:
                        try:
                            bus().send(row.topic, envl)
                            row.status, row.sent_at = "sent", datetime.now(timezone.utc).replace(tzinfo=None)
                            sent += 1
                            telemetry.counter("sh.events.published", event_type=row.event_type,
                                              service=telemetry.SERVICE_NAME)
                            log("event.published", event_type=row.event_type, event_id=row.event_id,
                                patient_ref=envl.get("patient_ref"))
                        except Exception as exc:
                            row.attempts = (row.attempts or 0) + 1
                            telemetry.mark_error(sp, "EVENT_PUBLISH_FAILED")
                            telemetry.counter("sh.events.publish_failed", event_type=row.event_type,
                                              service=telemetry.SERVICE_NAME)
                            log("event.publish_failed", "ERROR", error_code="EVENT_PUBLISH_FAILED",
                                event_type=row.event_type, event_id=row.event_id, attempts=row.attempts,
                                exception=type(exc).__name__)
                            break  # keep ordering; retry on next tick (backoff = interval)
                finally:
                    correlation_id_var.reset(token)
        return sent


# ------------------------------------------------------------------------------------------ consumer
class PoisonMessage(Exception):
    """Raise from a handler for data that can never succeed: message goes straight to dead-letter."""


class Consumer(threading.Thread):
    """Idempotent consumer for one subscription. handlers: {event_type: fn(session, envelope)}."""

    def __init__(self, db, ProcessedEvent, topic: str, subscription: str, handlers: dict, FailedWork=None):
        super().__init__(daemon=True, name=f"consumer-{topic}")
        self.db, self.ProcessedEvent, self.FailedWork = db, ProcessedEvent, FailedWork
        self.topic, self.sub, self.handlers = topic, subscription, handlers
        self.paused = False

    def run(self) -> None:
        backoff = 0.5
        while True:
            if self.paused:
                time.sleep(1)
                continue
            try:
                msgs = bus().receive(self.topic, self.sub, 10)
                backoff = 0.5
            except Exception:
                time.sleep(backoff)
                backoff = min(backoff * 2, 10)
                continue
            for m in msgs:
                self.handle(m)
            if not msgs:
                time.sleep(0.4)

    def handle(self, m: dict) -> str:
        envl = m.get("body")
        valid = isinstance(envl, dict) and all(k in envl for k in REQUIRED_FIELDS) and isinstance(envl.get("data"), dict)
        parent = telemetry.context_from_traceparent(envl.get("traceparent")) if isinstance(envl, dict) else None
        etype = envl.get("event_type", "unknown") if isinstance(envl, dict) else "unknown"
        set_correlation_id(envl.get("correlation_id") if isinstance(envl, dict) else None)
        with telemetry.tracer.start_as_current_span(
                "event.consume", context=parent, kind=trace.SpanKind.CONSUMER,
                attributes={"event_type": etype, "event_id": (envl or {}).get("event_id", "") if isinstance(envl, dict) else "",
                            "delivery_count": m.get("delivery_count", 1), "messaging.subscription": self.sub}) as sp:
            if not valid:
                telemetry.mark_error(sp, "EVENT_DEAD_LETTER")
                self._dead(m, etype, "MalformedEnvelope", "envelope failed validation")
                return "dead_lettered"
            try:
                with self.db.session() as s:
                    if s.get(self.ProcessedEvent, envl["event_id"]):
                        log("event.duplicate_ignored", event_type=etype, event_id=envl["event_id"])
                        bus().complete(m)
                        return "duplicate"
                    handler = self.handlers.get(etype)
                    if handler:
                        handler(s, envl)
                    s.add(self.ProcessedEvent(event_id=envl["event_id"], event_type=etype))
                bus().complete(m)
                lat = self._latency_ms(envl)
                telemetry.counter("sh.events.consumed", event_type=etype, service=telemetry.SERVICE_NAME)
                if lat is not None:
                    telemetry.histogram("sh.events.latency_ms", lat, event_type=etype)
                sp.set_attribute("latency_ms", lat if lat is not None else -1)
                sp.set_attribute("correlation_id", envl.get("correlation_id") or "")
                log("event.consumed", event_type=etype, event_id=envl["event_id"],
                    patient_ref=envl.get("patient_ref"), duration_ms=lat)
                return "ok"
            except PoisonMessage as exc:
                telemetry.mark_error(sp, "EVENT_DEAD_LETTER")
                self._dead(m, etype, "PoisonMessage", str(exc)[:200])
                return "dead_lettered"
            except Exception as exc:
                telemetry.mark_error(sp, "EVENT_CONSUME_FAILED")
                log("event.consume_failed", "ERROR", error_code="EVENT_CONSUME_FAILED", event_type=etype,
                    event_id=envl.get("event_id"), exception=type(exc).__name__,
                    delivery_count=m.get("delivery_count"))
                try:
                    bus().abandon(m)  # broker redelivers; after max delivery count it dead-letters
                except Exception:
                    pass
                return "abandoned"

    def _dead(self, m, etype, reason, desc):
        try:
            bus().dead_letter(m, reason, desc)
        except Exception:
            pass
        telemetry.counter("sh.events.dead_lettered", event_type=etype, service=telemetry.SERVICE_NAME)
        log("event.dead_lettered", "ERROR", error_code="EVENT_DEAD_LETTER", event_type=etype, reason=reason)
        if self.FailedWork is not None:
            try:
                with self.db.session() as s:
                    s.add(self.FailedWork(kind="dead_letter", ref=f"{self.topic}/{self.sub}",
                                          error_code="EVENT_DEAD_LETTER", payload={"reason": reason, "event_type": etype}))
            except Exception:
                pass

    @staticmethod
    def _latency_ms(envl):
        try:
            t = datetime.fromisoformat(envl["occurred_at"].replace("Z", "+00:00"))
            return round((datetime.now(timezone.utc) - t).total_seconds() * 1000, 1)
        except Exception:
            return None


def load_schema(event_type: str) -> dict | None:
    p = ROOT / "events" / "schemas" / f"{event_type}.json"
    return json.loads(p.read_text()) if p.exists() else None


__all__ = ["publish", "OutboxRelay", "Consumer", "PoisonMessage", "make_envelope", "bus", "TOPOLOGY",
           "EVENT_TOPIC", "load_schema", "Path"]
