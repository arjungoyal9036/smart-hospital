"""Notification Service: templates, scheduling (confirmation now, reminders 24 h and 2 h before a visit),
mock SMS and email providers, delivery status, retry with backoff and failed-work re-drive (NOT-1).
Sending is idempotent: every notification has a unique idempotency key derived from the triggering event,
so a redelivered event (or a restart) never sends two messages (T3). Owns: templates, notifications."""
from __future__ import annotations

import random
import time
import uuid
from datetime import datetime, timedelta

from fastapi import Depends
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from common import telemetry
from common.auth import Caller, require_role
from common.config import env
from common.db import JSON, Column, Database, DateTime, Integer, String, declarative_base, platform_tables, utcnow
from common.errors import AppError, NotFound
from common.http import ServiceClient
from common.logging import log
from common.service import create_service

SERVICE = "notification-service"
Base = declarative_base()
Outbox, ProcessedEvent, Audit, FailedWork = platform_tables(Base)
patients = ServiceClient("patient-service", timeout=2.0, retries=1)
PROVIDER = {"failure_rate": float(env("MOCK_PROVIDER_FAILURE_RATE", "0.0"))}  # drill 4 changes it at runtime

TEMPLATES = {
    "welcome": "Welcome to CityCare, {first_name}. Your patient id is {patient_id}.",
    "appointment_confirmed": "Hi {first_name}, your {department} appointment is confirmed for {slot}. Ref {appointment_id}.",
    "reminder_24h": "Reminder: {department} appointment tomorrow at {slot_time}. Reply C to cancel.",
    "reminder_2h": "Reminder: your {department} appointment starts at {slot_time} (in about 2 hours).",
    "appointment_rescheduled": "Your appointment {appointment_id} moved to {slot}.",
    "appointment_cancelled": "Your appointment {appointment_id} on {slot} was cancelled.",
    "waitlist_offer": "A {department} slot opened at {slot}. Open the CityCare app to claim it.",
    "lab_result_ready": "Lab result ready for order {order_id} ({test}){flag_note}.",
    "critical_lab_value": "CRITICAL: {test} for order {order_id} is {flag}. Please acknowledge in the doctor portal.",
    "critical_ward_desk": "Critical value detected for order {order_id} ({test}). Doctor has been paged.",
    "stock_low": "Stock for {drug_id} is at {level} (reorder level {reorder_level}).",
    "admitted": "{first_name} has been admitted to {ward}, bed {bed_id}.",
    "discharged": "Discharge recorded. Your discharge instructions and bill will follow.",
    "invoice_generated": "Your CityCare bill {invoice_id} for INR {amount} is ready in the app.",
    "payment_received": "Payment of INR {amount} received for {invoice_id}. Thank you.",
    "bill_explanation": "Your bill explained: {text}",
    "discharge_instructions": "Discharge instructions: {text}",
    "generic": "{text}",
}


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(String(12), primary_key=True)
    idempotency_key = Column(String(120), unique=True, nullable=False)
    recipient_type = Column(String(12))  # patient | doctor | role
    recipient_id = Column(String(32), index=True)
    channel = Column(String(8))
    template = Column(String(40))
    params = Column(JSON)
    priority = Column(String(8), default="normal")
    ref = Column(String(40), index=True)  # business reference (appointment / order / invoice id)
    due_at = Column(DateTime, index=True)
    status = Column(String(12), default="scheduled", index=True)  # scheduled|sent|retrying|failed|cancelled
    attempts = Column(Integer, default=0)
    last_error = Column(String(60))
    provider_ref = Column(String(40))
    created_at = Column(DateTime, default=utcnow)
    sent_at = Column(DateTime)


db = Database(SERVICE)
Base.metadata.create_all(db.engine)


def schedule(s, key, recipient_type, recipient_id, template, params, due_at=None, channel=None, priority="normal", ref=None):
    """Insert-if-absent on the idempotency key."""
    if s.query(Notification).filter(Notification.idempotency_key == key).count():
        return None
    n = Notification(id="NT-" + uuid.uuid4().hex[:6].upper(), idempotency_key=key, recipient_type=recipient_type,
                     recipient_id=recipient_id, template=template, params=params, due_at=due_at or utcnow(),
                     channel=channel, priority=priority, ref=ref)
    s.add(n)
    return n


def _slot_dt(slot: str) -> datetime:
    local = datetime.strptime(slot, "%Y-%m-%dT%H:%M")
    return local - (datetime.now() - utcnow())  # convert local wall time to naive UTC


def _pid(e):
    return e["data"].get("patient_id")


def on_booked(s, e):
    d = e["data"]
    pid = d.get("patient_id") or _lookup_patient(d["appointment_id"])
    p = {"department": d.get("department", "").replace("_", " ").title(), "slot": d["slot"].replace("T", " "),
         "slot_time": d["slot"][11:], "appointment_id": d["appointment_id"]}
    schedule(s, f"{e['event_id']}:confirm", "patient", pid, "appointment_confirmed", p, ref=d["appointment_id"])
    when = _slot_dt(d["slot"])
    for tpl, delta in (("reminder_24h", timedelta(hours=24)), ("reminder_2h", timedelta(hours=2))):
        due = when - delta
        if due > utcnow():
            schedule(s, f"{d['appointment_id']}:{d['slot']}:{tpl}", "patient", pid, tpl, p, due_at=due, ref=d["appointment_id"])


def _lookup_patient(appointment_id):
    return ServiceClient("appointment-service").get(f"/v1/appointments/{appointment_id}")["patient_id"]


def _cancel_pending(s, appointment_id):
    for n in s.query(Notification).filter(Notification.ref == appointment_id, Notification.status == "scheduled",
                                          Notification.template.in_(["reminder_24h", "reminder_2h"])):
        n.status = "cancelled"


def on_rescheduled(s, e):
    d = e["data"]
    _cancel_pending(s, d["appointment_id"])
    pid = _lookup_patient(d["appointment_id"])
    on_booked(s, {**e, "data": {**d, "patient_id": pid}})
    schedule(s, f"{e['event_id']}:resched", "patient", pid, "appointment_rescheduled",
             {"appointment_id": d["appointment_id"], "slot": d["slot"].replace("T", " ")}, ref=d["appointment_id"])


def on_cancelled(s, e):
    d = e["data"]
    _cancel_pending(s, d["appointment_id"])
    pid = _lookup_patient(d["appointment_id"])
    schedule(s, f"{e['event_id']}:cancel", "patient", pid, "appointment_cancelled",
             {"appointment_id": d["appointment_id"], "slot": d["slot"].replace("T", " ")}, ref=d["appointment_id"])


def on_waitlist(s, e):
    d = e["data"]
    pid = d.get("patient_id")
    if not pid:
        return
    schedule(s, f"{e['event_id']}:offer", "patient", pid, "waitlist_offer",
             {"department": d["department"].replace("_", " ").title(), "slot": d["slot"].replace("T", " ")}, ref=d["slot_id"])


def on_registered(s, e):
    d = e["data"]
    schedule(s, f"{e['event_id']}:welcome", "patient", d["patient_id"], "welcome", {"patient_id": d["patient_id"]})


def on_lab_result(s, e):
    d = e["data"]
    if d.get("doctor_id") and d.get("abnormal") and not d.get("critical"):
        schedule(s, f"{e['event_id']}:doc", "doctor", d["doctor_id"], "lab_result_ready",
                 {"order_id": d["order_id"], "test": d["test"], "flag_note": " - abnormal"}, channel="app", ref=d["order_id"])


def on_critical(s, e):
    d = e["data"]
    # The Lab Results Agent pages the doctor (L3). The service independently informs the ward desk.
    schedule(s, f"{e['event_id']}:desk", "role", "ward_desk", "critical_ward_desk",
             {"order_id": d["order_id"], "test": d["test"]}, channel="app", priority="high", ref=d["order_id"])


def on_stock_low(s, e):
    d = e["data"]
    schedule(s, f"{e['event_id']}:stock", "role", "pharmacy_store", "stock_low",
             {"drug_id": d["drug_id"], "level": d["level"], "reorder_level": d.get("reorder_level")}, channel="email")


def on_admitted(s, e):
    d = e["data"]
    schedule(s, f"{e['event_id']}:adm", "patient", d["patient_id"], "admitted", {"ward": d.get("ward"), "bed_id": d.get("bed_id")})


def on_discharged(s, e):
    d = e["data"]
    if d.get("reason") != "cancelled":
        schedule(s, f"{e['event_id']}:dis", "patient", d["patient_id"], "discharged", {})


def on_invoice(s, e):
    d = e["data"]
    schedule(s, f"{e['event_id']}:inv", "patient", d["patient_id"], "invoice_generated",
             {"invoice_id": d["invoice_id"], "amount": f"{d['amount']:.2f}"}, ref=d["invoice_id"])


def on_payment(s, e):
    d = e["data"]
    schedule(s, f"{e['event_id']}:pay", "patient", d["patient_id"], "payment_received",
             {"invoice_id": d["invoice_id"], "amount": f"{d['amount']:.2f}"}, ref=d["invoice_id"])


class MockProvider:
    """Mock SMS / email gateway. MOCK_PROVIDER_FAILURE_RATE injects transient failures."""

    def send(self, channel, address, text):
        time.sleep(0.02)
        if random.random() < PROVIDER["failure_rate"]:
            raise RuntimeError("provider_unavailable")
        return f"{channel.upper()}-{uuid.uuid4().hex[:10]}"


provider = MockProvider()


def dispatcher():
    while True:
        try:
            dispatch_once()
        except Exception as exc:
            log("notification.dispatch_error", "ERROR", exception=type(exc).__name__)
        time.sleep(1.0)


def dispatch_once():
    with db.session() as s:
        due = (s.query(Notification).filter(Notification.status.in_(["scheduled", "retrying"]), Notification.due_at <= utcnow())
               .order_by(Notification.priority.desc(), Notification.due_at).limit(20).all())
        for n in due:
            with telemetry.span("notification.send", template=n.template, channel=n.channel or "auto", attempt=n.attempts + 1):
                try:
                    params = dict(n.params or {})
                    channel, address = n.channel, "in-app"
                    if n.recipient_type == "patient":
                        contact = patients.get(f"/v1/patients/{n.recipient_id}/contact")
                        if n.template.startswith("reminder") and not contact.get("reminders_consent"):
                            n.status = "cancelled"
                            n.last_error = "no_consent"
                            continue
                        channel, address = channel or contact["channel"], contact["address"]
                        params.setdefault("first_name", contact.get("first_name", ""))
                    text = TEMPLATES.get(n.template, "{text}").format_map(_Safe(params))
                    n.provider_ref = provider.send(channel or "app", address, text)
                    n.status, n.sent_at, n.channel = "sent", utcnow(), channel or "app"
                    n.attempts += 1
                    telemetry.counter("sh.notifications", status="sent", channel=n.channel, template=n.template)
                    log("notification.sent", template=n.template, channel=n.channel, attempts=n.attempts)
                except Exception as exc:
                    n.attempts += 1
                    code = getattr(exc, "code", None) or type(exc).__name__
                    n.last_error = str(code)[:60]
                    if n.attempts >= 3:
                        n.status = "failed"
                        s.add(FailedWork(kind="notification", ref=n.id, error_code="NOTIFICATION_FAILED",
                                         payload={"template": n.template}))
                        telemetry.counter("sh.notifications", status="failed", channel=n.channel or "auto", template=n.template)
                        log("notification.failed", "ERROR", error_code="NOTIFICATION_FAILED", template=n.template)
                    else:
                        n.status = "retrying"
                        n.due_at = utcnow() + timedelta(seconds=2 * (2 ** n.attempts))
                        telemetry.counter("sh.notifications", status="retry", channel=n.channel or "auto", template=n.template)
                        log("notification.retry", "WARNING", template=n.template, attempts=n.attempts, error_code=n.last_error)


class _Safe(dict):
    def __missing__(self, k):
        return ""


app = create_service(SERVICE, title="Notification Service", db=db, ProcessedEvent=ProcessedEvent, FailedWork=FailedWork,
                     consumers={
                         "appointment-events": {"AppointmentBooked": on_booked, "AppointmentRescheduled": on_rescheduled,
                                                "AppointmentCancelled": on_cancelled, "WaitlistSlotOffered": on_waitlist},
                         "patient-events": {"PatientRegistered": on_registered},
                         "lab-events": {"LabResultReady": on_lab_result, "CriticalLabValueDetected": on_critical},
                         "pharmacy-events": {"StockBelowReorderLevel": on_stock_low},
                         "bed-events": {"PatientAdmitted": on_admitted, "PatientDischarged": on_discharged},
                         "billing-events": {"InvoiceGenerated": on_invoice, "PaymentReceived": on_payment}},
                     background=[dispatcher],
                     description="Templates, scheduling, mock SMS/email, delivery status and retries.")


def nview(n: Notification, text=True):
    out = {"id": n.id, "recipient_type": n.recipient_type, "recipient_id": n.recipient_id, "channel": n.channel,
           "template": n.template, "priority": n.priority, "ref": n.ref, "status": n.status, "attempts": n.attempts,
           "last_error": n.last_error, "due_at": n.due_at.isoformat() + "Z",
           "sent_at": n.sent_at.isoformat() + "Z" if n.sent_at else None}
    if text:
        out["text"] = TEMPLATES.get(n.template, "{text}").format_map(_Safe(n.params or {}))
    return out


class NotificationIn(BaseModel):
    recipient_type: str = Field(pattern="^(patient|doctor|role)$")
    recipient_id: str
    template: str
    params: dict = {}
    channel: str | None = Field(default=None, pattern="^(sms|email|app)$")
    priority: str = Field(default="normal", pattern="^(normal|high)$")
    idempotency_key: str | None = Field(default=None, max_length=120)
    ref: str | None = None


@app.post("/v1/notifications", status_code=201, tags=["v1"])
def create(body: NotificationIn, c: Caller = Depends(require_role("service", "doctor", "nurse", "billing_officer", "receptionist"))):
    if body.template not in TEMPLATES:
        raise AppError("VALIDATION_ERROR", "unknown template", 422)
    key = body.idempotency_key or f"adhoc:{uuid.uuid4().hex}"
    try:
        with db.session() as s:
            existing = s.query(Notification).filter(Notification.idempotency_key == key).one_or_none()
            if existing:
                return {**nview(existing, text=False), "duplicate": True}
            n = schedule(s, key, body.recipient_type, body.recipient_id, body.template, body.params, channel=body.channel,
                         priority=body.priority, ref=body.ref)
            return nview(n, text=False)
    except IntegrityError:
        raise AppError("DB_CONFLICT", "duplicate idempotency key", 409)


@app.get("/v1/notifications/{nid}", tags=["v1"])
def get_one(nid: str, c: Caller = Depends(require_role("service", "doctor", "receptionist", "administrator", "sre"))):
    with db.session() as s:
        n = s.get(Notification, nid)
        if not n:
            raise NotFound("notification")
        return nview(n, text=c.role != "sre")


@app.get("/v1/notifications", tags=["v1"])
def list_(recipient_id: str | None = None, ref: str | None = None, status: str | None = None,
          c: Caller = Depends(require_role("service", "receptionist", "administrator", "sre", "billing_officer"))):
    with db.session() as s:
        q = s.query(Notification)
        if recipient_id:
            q = q.filter(Notification.recipient_id == recipient_id)
        if ref:
            q = q.filter(Notification.ref == ref)
        if status:
            q = q.filter(Notification.status.in_(status.split(",")))
        return [nview(n, text=c.role not in ("sre",)) for n in q.order_by(Notification.created_at.desc()).limit(100)]


@app.get("/v1/inbox", tags=["v1"])
def inbox(c: Caller = Depends(require_role("patient", "doctor", "nurse", "pharmacist"))):
    """Mock SMS/e-mail/app inbox of the signed-in user (demo view of what was 'sent')."""
    rid = c.patient_id if c.role == "patient" else c.claims.get("did") if c.role == "doctor" else \
        {"nurse": "ward_desk", "pharmacist": "pharmacy_store"}[c.role]
    with db.session() as s:
        rows = (s.query(Notification).filter(Notification.recipient_id == rid)
                .order_by(Notification.created_at.desc()).limit(50).all())
        return [nview(n) for n in rows]


@app.post("/admin/provider", tags=["admin"])
def provider_chaos(body: dict, c: Caller = Depends(require_role("sre", "administrator"))):
    """Incident drill 4: {"failure_rate": 1.0} makes the mock SMS / e-mail provider fail."""
    PROVIDER["failure_rate"] = max(0.0, min(1.0, float(body.get("failure_rate", 0))))
    log("chaos.provider", "WARNING", failure_rate=PROVIDER["failure_rate"])
    return PROVIDER


@app.post("/admin/redrive/{fid}", tags=["admin"])
def redrive(fid: int, c: Caller = Depends(require_role("sre", "administrator"))):
    with db.session() as s:
        f = s.get(FailedWork, fid)
        if not f or f.kind != "notification":
            raise NotFound("failed work item")
        n = s.get(Notification, f.ref)
        n.status, n.attempts, n.due_at = "retrying", 0, utcnow()
        f.redriven = True
        return {"notification": n.id, "status": n.status}
