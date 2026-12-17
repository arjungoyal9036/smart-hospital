"""Appointment Service: search free slots, book, reschedule, cancel, check in, walk-ins, waiting list,
no-shows (APP-1..3). Double booking is prevented by the `slot_locks` primary key: concurrent requests
for one slot race on the INSERT and all but one get 409 DB_CONFLICT. Owns: appointments, slot locks,
waiting list. Publishes AppointmentBooked/Rescheduled/Cancelled, PatientCheckedIn, AppointmentNoShow,
WaitlistSlotOffered through the outbox."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta

from fastapi import Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from common import telemetry
from common.audit import audit
from common.auth import STAFF, Caller, ensure_patient_scope, require_role
from common.db import Column, Database, DateTime, Integer, String, declarative_base, platform_tables, utcnow
from common.errors import AppError, NotFound, Validation
from common.events import publish
from common.http import ServiceClient
from common.logging import log
from common.privacy import patient_ref
from common.service import create_service

SERVICE = "appointment-service"
Base = declarative_base()
Outbox, ProcessedEvent, Audit, FailedWork = platform_tables(Base)
doctors = ServiceClient("doctor-staff-service", timeout=3.0)


class Appointment(Base):
    __tablename__ = "appointments"
    id = Column(String(12), primary_key=True)
    patient_id = Column(String(16), index=True, nullable=False)
    doctor_id = Column(String(8), index=True)
    department = Column(String(40), index=True)
    slot_id = Column(String(40))
    start = Column(String(16), index=True)
    status = Column(String(16), default="booked", index=True)
    channel = Column(String(12))
    walk_in = Column(Integer, default=0)
    created_at = Column(DateTime, default=utcnow)
    checked_in_at = Column(DateTime)
    started_at = Column(DateTime)
    version = Column(Integer, default=1)


class SlotLock(Base):
    __tablename__ = "slot_locks"
    slot_id = Column(String(40), primary_key=True)  # unique (doctor, slot) - the double-booking guard
    appointment_id = Column(String(12), nullable=False)


class WaitlistEntry(Base):
    __tablename__ = "waitlist"
    id = Column(String(12), primary_key=True)
    patient_id = Column(String(16), index=True)
    department = Column(String(40), index=True)
    day = Column(String(10), index=True)
    status = Column(String(12), default="waiting")
    offered_slot = Column(String(40))
    created_at = Column(DateTime, default=utcnow)


db = Database(SERVICE)
Base.metadata.create_all(db.engine)


def noshow_sweeper():
    """Marks booked appointments as no-show 30 minutes after the slot (business metric sh.appointments.noshow)."""
    while True:
        try:
            cutoff = (datetime.now() - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
            with db.session() as s:
                for a in s.query(Appointment).filter(Appointment.status == "booked", Appointment.start < cutoff).limit(50):
                    _mark_noshow(s, a)
        except Exception as exc:
            log("noshow.sweep_failed", "ERROR", exception=type(exc).__name__)
        time.sleep(60)


app = create_service(SERVICE, title="Appointment Service", db=db, Outbox=Outbox, FailedWork=FailedWork,
                     background=[noshow_sweeper],
                     description="Booking, rescheduling, cancellation, check-in and waiting list.")


def view(a: Appointment) -> dict:
    return {"id": a.id, "patient_id": a.patient_id, "doctor_id": a.doctor_id, "department": a.department,
            "slot_id": a.slot_id, "start": a.start, "status": a.status, "channel": a.channel, "walk_in": bool(a.walk_in),
            "checked_in_at": a.checked_in_at.isoformat() + "Z" if a.checked_in_at else None,
            "created_at": a.created_at.isoformat() + "Z" if a.created_at else None}


def _slot_from_doctor(slot_id: str) -> dict:
    try:
        doctor_id, start = slot_id.split("|")
        day = start[:10]
    except ValueError:
        raise Validation("invalid slot_id")
    for sl in doctors.get(f"/v1/doctors/{doctor_id}/slots", params={"date": day}):
        if sl["slot_id"] == slot_id:
            return sl
    raise AppError("SLOT_UNAVAILABLE", "Slot is not offered by the doctor's schedule", 409)


@app.get("/v1/slots", tags=["v1"])
def free_slots(department: str, date: str | None = None, limit: int = 60, c: Caller = Depends(require_role("patient", "service", *STAFF))):
    date = date or (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    slots = doctors.get("/v1/slots", params={"department": department, "date": date})
    now_key = datetime.now().strftime("%Y-%m-%dT%H:%M")
    with db.session() as s:
        ids = [x["slot_id"] for x in slots]
        locked = {r.slot_id for r in s.query(SlotLock.slot_id).filter(SlotLock.slot_id.in_(ids))} if ids else set()
    free = [{k: v for k, v in x.items() if k != "booked_hint"} for x in slots
            if x["slot_id"] not in locked and x["start"] > now_key]
    return free[:max(1, min(limit, 200))]


class BookIn(BaseModel):
    patient_id: str
    slot_id: str = Field(max_length=40)
    channel: str = Field(default="portal", pattern="^(agent|portal|reception)$")


@app.post("/v1/appointments", status_code=201, tags=["v1"])
def book(body: BookIn, request: Request, c: Caller = Depends(require_role("patient", "receptionist", "service"))):
    ensure_patient_scope(request, c, body.patient_id)
    if c.agent and body.channel != "agent":
        body.channel = "agent"
    slot = _slot_from_doctor(body.slot_id)
    if slot["start"] <= datetime.now().strftime("%Y-%m-%dT%H:%M"):
        raise Validation("slot is in the past")
    aid = "A-" + uuid.uuid4().hex[:6].upper()
    try:
        with db.session() as s:
            s.add(SlotLock(slot_id=body.slot_id, appointment_id=aid))
            s.flush()  # the INSERT races here: PK violation => someone else holds the slot
            a = Appointment(id=aid, patient_id=body.patient_id, doctor_id=slot["doctor_id"], department=slot["department"],
                            slot_id=body.slot_id, start=slot["start"], channel=body.channel)
            s.add(a)
            audit(s, Audit, c, "write.appointment", "appointments", patient_id=body.patient_id, purpose="booking")
            publish(s, Outbox, "AppointmentBooked",
                    {"appointment_id": aid, "doctor_id": slot["doctor_id"], "department": slot["department"],
                     "slot": slot["start"], "slot_id": body.slot_id, "channel": body.channel}, patient_id=body.patient_id)
    except IntegrityError:
        telemetry.counter("sh.appointments.conflicts", department=slot["department"])
        log("appointment.conflict", "WARNING", error_code="DB_CONFLICT", patient_ref=patient_ref(body.patient_id))
        raise AppError("DB_CONFLICT", "That slot was just booked by someone else", 409)
    telemetry.counter("sh.appointments.booked", channel=body.channel, department=slot["department"])
    log("appointment.booked", patient_ref=patient_ref(body.patient_id), channel=body.channel, department=slot["department"])
    return {**view(a), "doctor_name": slot["doctor_name"], "fee": slot["fee"]}


@app.get("/v1/appointments", tags=["v1"])
def list_appointments(request: Request, patient_id: str | None = None, doctor_id: str | None = None, date: str | None = None,
                      status: str | None = None, page: int = 1, page_size: int = 50,
                      c: Caller = Depends(require_role("patient", "receptionist", "doctor", "nurse", "billing_officer",
                                                       "administrator", "service"))):
    if c.role == "patient":
        patient_id = c.patient_id
    with db.session() as s:
        q = s.query(Appointment)
        if patient_id:
            q = q.filter(Appointment.patient_id == patient_id)
        if doctor_id:
            q = q.filter(Appointment.doctor_id == doctor_id)
        if date:
            q = q.filter(Appointment.start.like(date + "%"))
        if status:
            q = q.filter(Appointment.status.in_(status.split(",")))
        total = q.count()
        rows = q.order_by(Appointment.start).offset((page - 1) * page_size).limit(min(page_size, 200)).all()
        if patient_id:
            audit(s, Audit, c, "read.appointments", "appointments", patient_id=patient_id)
        return {"items": [view(a) for a in rows], "total": total, "page": page}


def _get(s, aid, request, c) -> Appointment:
    a = s.get(Appointment, aid)
    if not a:
        raise NotFound("appointment")
    ensure_patient_scope(request, c, a.patient_id)
    return a


@app.get("/v1/appointments/{aid}", tags=["v1"])
def get_appointment(aid: str, request: Request, c: Caller = Depends(require_role("patient", "service", *STAFF))):
    with db.session() as s:
        return view(_get(s, aid, request, c))


class RescheduleIn(BaseModel):
    slot_id: str = Field(max_length=40)
    version: int | None = None


@app.put("/v1/appointments/{aid}", tags=["v1"])
def reschedule(aid: str, body: RescheduleIn, request: Request,
               c: Caller = Depends(require_role("patient", "receptionist", "service"))):
    slot = _slot_from_doctor(body.slot_id)
    try:
        with db.session() as s:
            a = _get(s, aid, request, c)
            if a.status != "booked":
                raise AppError("INVALID_STATE", f"cannot reschedule a {a.status} appointment", 409)
            if body.version is not None and body.version != a.version:
                raise AppError("DB_CONFLICT", "appointment changed since you read it", 409)
            old_slot, old_start = a.slot_id, a.start
            s.add(SlotLock(slot_id=body.slot_id, appointment_id=aid))
            s.flush()
            lock = s.get(SlotLock, old_slot)
            if lock:
                s.delete(lock)
            a.slot_id, a.start, a.doctor_id, a.department = body.slot_id, slot["start"], slot["doctor_id"], slot["department"]
            a.version += 1
            audit(s, Audit, c, "write.appointment", "appointments", patient_id=a.patient_id, purpose="reschedule")
            publish(s, Outbox, "AppointmentRescheduled",
                    {"appointment_id": aid, "doctor_id": a.doctor_id, "slot": a.start, "slot_id": a.slot_id,
                     "previous_slot_id": old_slot, "previous_slot": old_start, "department": a.department},
                    patient_id=a.patient_id)
            _offer_to_waitlist(s, old_slot, a.department, old_start)
            return view(a)
    except IntegrityError:
        raise AppError("DB_CONFLICT", "That slot was just booked by someone else", 409)


@app.post("/v1/appointments/{aid}/cancel", tags=["v1"])
def cancel(aid: str, request: Request, c: Caller = Depends(require_role("patient", "receptionist", "service"))):
    with db.session() as s:
        a = _get(s, aid, request, c)
        if a.status not in ("booked",):
            raise AppError("INVALID_STATE", f"cannot cancel a {a.status} appointment", 409)
        a.status = "cancelled"
        a.version += 1
        lock = s.get(SlotLock, a.slot_id)
        if lock:
            s.delete(lock)
        audit(s, Audit, c, "write.appointment", "appointments", patient_id=a.patient_id, purpose="cancel")
        publish(s, Outbox, "AppointmentCancelled", {"appointment_id": aid, "slot_id": a.slot_id, "slot": a.start,
                                                    "department": a.department}, patient_id=a.patient_id)
        offered = _offer_to_waitlist(s, a.slot_id, a.department, a.start)
        telemetry.counter("sh.appointments.cancelled", department=a.department)
        return {**view(a), "offered_to_waitlist": bool(offered)}


def _offer_to_waitlist(s, slot_id, department, start):
    w = (s.query(WaitlistEntry).filter(WaitlistEntry.department == department, WaitlistEntry.day == start[:10],
                                       WaitlistEntry.status == "waiting").order_by(WaitlistEntry.created_at).first())
    if not w:
        return None
    w.status, w.offered_slot = "offered", slot_id
    publish(s, Outbox, "WaitlistSlotOffered", {"waitlist_id": w.id, "slot_id": slot_id, "slot": start,
                                               "department": department}, patient_id=w.patient_id)
    return w.id


class WaitlistIn(BaseModel):
    patient_id: str
    department: str
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


@app.post("/v1/waitlist", status_code=201, tags=["v1"])
def join_waitlist(body: WaitlistIn, request: Request, c: Caller = Depends(require_role("patient", "receptionist", "service"))):
    ensure_patient_scope(request, c, body.patient_id)
    with db.session() as s:
        w = WaitlistEntry(id="W-" + uuid.uuid4().hex[:6].upper(), **body.model_dump())
        s.add(w)
        audit(s, Audit, c, "write.waitlist", "waitlist", patient_id=body.patient_id)
        return {"id": w.id, "status": "waiting"}


@app.get("/v1/waitlist", tags=["v1"])
def list_waitlist(department: str | None = None, c: Caller = Depends(require_role("receptionist", "administrator"))):
    with db.session() as s:
        q = s.query(WaitlistEntry)
        if department:
            q = q.filter(WaitlistEntry.department == department)
        return [{"id": w.id, "patient_id": w.patient_id, "department": w.department, "day": w.day, "status": w.status,
                 "offered_slot": w.offered_slot} for w in q.order_by(WaitlistEntry.created_at.desc()).limit(100)]


@app.post("/v1/appointments/{aid}/checkin", tags=["v1"])
def checkin(aid: str, request: Request, c: Caller = Depends(require_role("receptionist", "nurse"))):
    with db.session() as s:
        a = _get(s, aid, request, c)
        if a.status != "booked":
            raise AppError("INVALID_STATE", f"cannot check in a {a.status} appointment", 409)
        a.status, a.checked_in_at = "checked_in", utcnow()
        a.version += 1
        audit(s, Audit, c, "write.appointment", "appointments", patient_id=a.patient_id, purpose="check-in")
        publish(s, Outbox, "PatientCheckedIn", {"appointment_id": aid, "patient_id": a.patient_id, "doctor_id": a.doctor_id, "department": a.department,
                                                "time": a.checked_in_at.isoformat() + "Z"}, patient_id=a.patient_id)
        telemetry.counter("sh.appointments.checkedin", department=a.department)
        return view(a)


class WalkInIn(BaseModel):
    patient_id: str
    department: str
    doctor_id: str | None = None


@app.post("/v1/walkins", status_code=201, tags=["v1"])
def walk_in(body: WalkInIn, c: Caller = Depends(require_role("receptionist"))):
    aid = "A-" + uuid.uuid4().hex[:6].upper()
    now = datetime.now()
    with db.session() as s:
        a = Appointment(id=aid, patient_id=body.patient_id, doctor_id=body.doctor_id, department=body.department,
                        slot_id=f"WALKIN|{aid}", start=now.strftime("%Y-%m-%dT%H:%M"), status="checked_in",
                        channel="reception", walk_in=1, checked_in_at=utcnow())
        s.add(a)
        audit(s, Audit, c, "write.appointment", "appointments", patient_id=body.patient_id, purpose="walk-in")
        publish(s, Outbox, "PatientCheckedIn", {"appointment_id": aid, "patient_id": body.patient_id, "doctor_id": body.doctor_id,
                                                "department": body.department, "walk_in": True,
                                                "time": a.checked_in_at.isoformat() + "Z"}, patient_id=body.patient_id)
    telemetry.counter("sh.appointments.booked", channel="reception", department=body.department)
    telemetry.counter("sh.appointments.checkedin", department=body.department)
    return view(a)


@app.post("/v1/appointments/{aid}/start", tags=["v1"])
def start_consultation(aid: str, request: Request, c: Caller = Depends(require_role("doctor"))):
    with db.session() as s:
        a = _get(s, aid, request, c)
        if a.status != "checked_in":
            raise AppError("INVALID_STATE", f"cannot start a {a.status} appointment", 409)
        a.status, a.started_at = "in_consultation", utcnow()
        wait = (a.started_at - a.checked_in_at).total_seconds() * 1000
        telemetry.histogram("sh.opd.wait_ms", wait, department=a.department)
        audit(s, Audit, c, "write.appointment", "appointments", patient_id=a.patient_id, purpose="consultation")
        return {**view(a), "wait_ms": round(wait)}


@app.post("/v1/appointments/{aid}/complete", tags=["v1"])
def complete(aid: str, request: Request, c: Caller = Depends(require_role("doctor"))):
    with db.session() as s:
        a = _get(s, aid, request, c)
        a.status = "completed"
        return view(a)


def _mark_noshow(s, a):
    a.status = "no_show"
    lock = s.get(SlotLock, a.slot_id)
    if lock:
        s.delete(lock)
    publish(s, Outbox, "AppointmentNoShow", {"appointment_id": a.id, "department": a.department}, patient_id=a.patient_id)
    telemetry.counter("sh.appointments.noshow", department=a.department)


@app.post("/v1/appointments/{aid}/noshow", tags=["v1"])
def noshow(aid: str, request: Request, c: Caller = Depends(require_role("receptionist"))):
    with db.session() as s:
        a = _get(s, aid, request, c)
        if a.status != "booked":
            raise AppError("INVALID_STATE", "only booked appointments can be no-shows", 409)
        _mark_noshow(s, a)
        return view(a)


@app.get("/v1/stats/today", tags=["v1"])
def stats_today(c: Caller = Depends(require_role("administrator", "receptionist", "service", "sre"))):
    """Aggregates only (no patient data) - used by the Operations Agent."""
    today = datetime.now().strftime("%Y-%m-%d")
    with db.session() as s:
        rows = s.query(Appointment).filter(Appointment.start.like(today + "%")).all()
        waiting = [a for a in rows if a.status == "checked_in"]
        now = utcnow()
        by_dept: dict[str, dict] = {}
        for a in rows:
            d = by_dept.setdefault(a.department or "unknown", {"booked": 0, "checked_in": 0, "waiting_now": 0, "no_show": 0,
                                                               "max_wait_min": 0, "remaining": 0})
            d["booked"] += 1
            if a.status == "no_show":
                d["no_show"] += 1
            if a.status == "booked":
                d["remaining"] += 1
            if a.checked_in_at:
                d["checked_in"] += 1
        for a in waiting:
            d = by_dept[a.department or "unknown"]
            d["waiting_now"] += 1
            d["max_wait_min"] = max(d["max_wait_min"], round((now - a.checked_in_at).total_seconds() / 60, 1))
        # no-show risk: share of remaining bookings made > 7 days ago or via phone-free channels (simple heuristic)
        tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        tmr = s.query(Appointment).filter(Appointment.start.like(tomorrow + "%"), Appointment.status == "booked").all()
        hist = s.query(Appointment).filter(Appointment.status.in_(["no_show", "completed", "checked_in", "in_consultation"])).count()
        ns = s.query(Appointment).filter(Appointment.status == "no_show").count()
        base = (ns / hist) if hist else 0.22  # spec 1.2: 20-25 percent historical no-shows
        return {"date": today, "departments": by_dept, "total_booked": len(rows),
                "waiting_now": len(waiting), "tomorrow_booked": len(tmr), "historical_noshow_rate": round(base, 3),
                "expected_noshows_tomorrow": round(len(tmr) * base, 1),
                "query": "appointment-service GET /v1/stats/today"}
