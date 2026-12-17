"""Doctor and Staff Service: departments, doctors, weekly availability and slot generation; slots can be
created, blocked and queried by department and date (DOC-1). Consumes appointment events to keep a
read-model of booked slots. Owns: doctors, departments, availability, blocks, extra sessions."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import Depends
from pydantic import BaseModel, Field

from common.audit import audit
from common.auth import ROLES, Caller, require_role
from common.db import JSON, Column, Database, DateTime, Integer, String, declarative_base, platform_tables, utcnow
from common.errors import NotFound, Validation
from common.seed import load_seed
from common.service import create_service

SERVICE = "doctor-staff-service"
Base = declarative_base()
Outbox, ProcessedEvent, Audit, FailedWork = platform_tables(Base)


class Department(Base):
    __tablename__ = "departments"
    id = Column(String(40), primary_key=True)
    name = Column(String(80))
    location = Column(String(120))


class Doctor(Base):
    __tablename__ = "doctors"
    id = Column(String(8), primary_key=True)
    name = Column(String(80))
    department = Column(String(40), index=True)
    fee = Column(Integer)
    working_days = Column(JSON)
    sessions = Column(JSON)
    slot_minutes = Column(Integer, default=20)


class SlotBlock(Base):
    __tablename__ = "slot_blocks"
    id = Column(Integer, primary_key=True, autoincrement=True)
    doctor_id = Column(String(8), index=True)
    start = Column(String(16), index=True)  # YYYY-MM-DDTHH:MM
    reason = Column(String(80))


class ExtraSession(Base):
    __tablename__ = "extra_sessions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    doctor_id = Column(String(8), index=True)
    day = Column(String(10), index=True)
    start = Column(String(5))
    end = Column(String(5))


class BookedSlot(Base):  # read model fed by AppointmentBooked / Rescheduled / Cancelled
    __tablename__ = "booked_slots"
    slot_id = Column(String(40), primary_key=True)
    appointment_id = Column(String(16))
    updated_at = Column(DateTime, default=utcnow)


db = Database(SERVICE)
Base.metadata.create_all(db.engine)


def _seed():
    with db.session() as s:
        if s.query(Department).count():
            return
        for d in load_seed("departments"):
            s.add(Department(**d))
        for d in load_seed("doctors"):
            s.add(Doctor(**d))


_seed()


def on_booked(s, e):
    d = e["data"]
    if d.get("previous_slot_id"):
        row = s.get(BookedSlot, d["previous_slot_id"])
        if row:
            s.delete(row)
    s.merge(BookedSlot(slot_id=d["slot_id"], appointment_id=d["appointment_id"]))


def on_cancelled(s, e):
    row = s.get(BookedSlot, e["data"]["slot_id"])
    if row:
        s.delete(row)


app = create_service(SERVICE, title="Doctor and Staff Service", db=db, ProcessedEvent=ProcessedEvent, FailedWork=FailedWork,
                     consumers={"appointment-events": {"AppointmentBooked": on_booked, "AppointmentRescheduled": on_booked,
                                                       "AppointmentCancelled": on_cancelled}},
                     description="Doctors, departments, schedules and slot availability.")


def generate_slots(s, doc: Doctor, day: date) -> list[dict]:
    sessions = list(doc.sessions) if day.weekday() in (doc.working_days or []) else []
    sessions += [[x.start, x.end] for x in s.query(ExtraSession).filter(ExtraSession.doctor_id == doc.id,
                                                                         ExtraSession.day == day.isoformat())]
    blocked = {b.start for b in s.query(SlotBlock).filter(SlotBlock.doctor_id == doc.id,
                                                          SlotBlock.start.like(day.isoformat() + "%"))}
    booked = {b.slot_id for b in s.query(BookedSlot).filter(BookedSlot.slot_id.like(f"{doc.id}|{day.isoformat()}%"))}
    out = []
    for start, end in sessions:
        t = datetime.combine(day, datetime.strptime(start, "%H:%M").time())
        stop = datetime.combine(day, datetime.strptime(end, "%H:%M").time())
        while t + timedelta(minutes=doc.slot_minutes) <= stop:
            key = t.strftime("%Y-%m-%dT%H:%M")
            if key not in blocked:
                sid = f"{doc.id}|{key}"
                out.append({"slot_id": sid, "doctor_id": doc.id, "doctor_name": doc.name, "department": doc.department,
                            "start": key, "minutes": doc.slot_minutes, "fee": doc.fee, "booked_hint": sid in booked})
            t += timedelta(minutes=doc.slot_minutes)
    return out


def parse_day(d: str) -> date:
    try:
        return date.fromisoformat(d)
    except ValueError:
        raise Validation("date must be YYYY-MM-DD")


@app.get("/v1/departments", tags=["v1"])
def departments():  # public data (spec 6.1)
    with db.session() as s:
        return [{"id": d.id, "name": d.name, "location": d.location} for d in s.query(Department).order_by(Department.name)]


@app.get("/v1/doctors", tags=["v1"])
def doctors(department: str | None = None, c: Caller = Depends(require_role(*ROLES, "service"))):
    with db.session() as s:
        q = s.query(Doctor)
        if department:
            q = q.filter(Doctor.department == department)
        return [{"id": d.id, "name": d.name, "department": d.department, "fee": d.fee, "slot_minutes": d.slot_minutes}
                for d in q.order_by(Doctor.id)]


@app.get("/v1/doctors/{doctor_id}", tags=["v1"])
def doctor(doctor_id: str, c: Caller = Depends(require_role(*ROLES, "service"))):
    with db.session() as s:
        d = s.get(Doctor, doctor_id)
        if not d:
            raise NotFound("doctor")
        return {"id": d.id, "name": d.name, "department": d.department, "fee": d.fee, "working_days": d.working_days,
                "sessions": d.sessions, "slot_minutes": d.slot_minutes}


@app.get("/v1/doctors/{doctor_id}/slots", tags=["v1"])
def doctor_slots(doctor_id: str, date: str, c: Caller = Depends(require_role(*ROLES, "service"))):
    with db.session() as s:
        d = s.get(Doctor, doctor_id)
        if not d:
            raise NotFound("doctor")
        return generate_slots(s, d, parse_day(date))


@app.get("/v1/slots", tags=["v1"])
def slots(department: str, date: str, c: Caller = Depends(require_role(*ROLES, "service"))):
    day = parse_day(date)
    with db.session() as s:
        out = []
        for d in s.query(Doctor).filter(Doctor.department == department).order_by(Doctor.id):
            out += generate_slots(s, d, day)
        return sorted(out, key=lambda x: (x["start"], x["doctor_id"]))


class ExtraSessionIn(BaseModel):
    doctor_id: str
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    start: str = Field(pattern=r"^\d{2}:\d{2}$")
    end: str = Field(pattern=r"^\d{2}:\d{2}$")


@app.post("/v1/slots", status_code=201, tags=["v1"])
def create_slots(body: ExtraSessionIn, c: Caller = Depends(require_role("administrator", "receptionist"))):
    if body.end <= body.start:
        raise Validation("end must be after start")
    with db.session() as s:
        if not s.get(Doctor, body.doctor_id):
            raise NotFound("doctor")
        s.add(ExtraSession(**body.model_dump()))
        audit(s, Audit, c, "write.schedule", "slots")
    return {"status": "created"}


class BlockIn(BaseModel):
    doctor_id: str
    start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
    reason: str = Field(default="unavailable", max_length=80)


@app.post("/v1/slots/block", status_code=201, tags=["v1"])
def block_slot(body: BlockIn, c: Caller = Depends(require_role("administrator", "receptionist", "doctor"))):
    with db.session() as s:
        s.add(SlotBlock(**body.model_dump()))
        audit(s, Audit, c, "write.schedule", "slots")
    return {"status": "blocked"}


class WeeklyIn(BaseModel):
    working_days: list[int] = Field(min_length=0, max_length=7)
    sessions: list[list[str]]
    slot_minutes: int = Field(default=20, ge=5, le=120)


@app.put("/v1/doctors/{doctor_id}/availability", tags=["v1"])
def weekly(doctor_id: str, body: WeeklyIn, c: Caller = Depends(require_role("administrator"))):
    with db.session() as s:
        d = s.get(Doctor, doctor_id)
        if not d:
            raise NotFound("doctor")
        d.working_days, d.sessions, d.slot_minutes = body.working_days, body.sessions, body.slot_minutes
        audit(s, Audit, c, "write.schedule", "doctors")
    return {"status": "updated"}
