"""Bed and Ward Service: wards and beds, admit / transfer / discharge with one patient per bed, occupancy
(gauge sh.beds.occupancy_ratio per ward), PatientAdmitted / PatientDischarged events (BED-1).
Admission -> discharge -> invoice is a choreographed saga: Billing reacts to these events; a cancelled
admission publishes PatientDischarged with reason=cancelled and days=0, which Billing treats as a
compensation (no bed charge beyond day 0). Owns: wards, beds, admissions."""
from __future__ import annotations

import math
import uuid

from fastapi import Depends
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from common import telemetry
from common.audit import audit
from common.auth import Caller, require_role
from common.db import Column, Database, DateTime, Integer, String, declarative_base, platform_tables, utcnow
from common.errors import AppError, NotFound
from common.events import publish
from common.seed import load_seed
from common.service import create_service

SERVICE = "bed-ward-service"
Base = declarative_base()
Outbox, ProcessedEvent, Audit, FailedWork = platform_tables(Base)


class Ward(Base):
    __tablename__ = "wards"
    id = Column(String(12), primary_key=True)
    name = Column(String(60))
    daily_rate = Column(Integer)


class Bed(Base):
    __tablename__ = "beds"
    id = Column(String(16), primary_key=True)
    ward_id = Column(String(12), index=True)
    status = Column(String(16), default="free")  # free | occupied | cleaning | blocked
    # unique: a bed can belong to one patient at a time (NULL allowed for free beds)
    current_admission = Column(String(12), unique=True)


class Admission(Base):
    __tablename__ = "admissions"
    id = Column(String(12), primary_key=True)
    patient_id = Column(String(16), index=True)
    bed_id = Column(String(16))
    ward_id = Column(String(12))
    doctor_id = Column(String(8))
    department = Column(String(40))
    reason = Column(String(200))
    status = Column(String(16), default="admitted", index=True)
    admitted_at = Column(DateTime, default=utcnow)
    discharged_at = Column(DateTime)


db = Database(SERVICE)
Base.metadata.create_all(db.engine)
with db.session() as _s:
    if not _s.query(Ward).count():
        for w in load_seed("wards"):
            _s.add(Ward(id=w["id"], name=w["name"], daily_rate=w["daily_rate"]))
            for n in range(1, w["beds"] + 1):
                _s.add(Bed(id=f"{w['id'].replace('W-', '')}-{n:02d}", ward_id=w["id"]))


app = create_service(SERVICE, title="Bed and Ward Service", db=db, Outbox=Outbox, FailedWork=FailedWork,
                     description="Wards, beds, admission, transfer, discharge and occupancy.")


def occupancy(s) -> dict:
    out = {}
    for w in s.query(Ward):
        beds = s.query(Bed).filter(Bed.ward_id == w.id).all()
        occ = sum(1 for b in beds if b.status == "occupied")
        out[w.id] = {"ward": w.name, "beds": len(beds), "occupied": occ, "free": sum(1 for b in beds if b.status == "free"),
                     "ratio": round(occ / len(beds), 3) if beds else 0}
        telemetry.gauge("sh.beds.occupancy_ratio", out[w.id]["ratio"], ward=w.id)
    return out


@app.get("/v1/wards", tags=["v1"])
def wards(c: Caller = Depends(require_role("nurse", "doctor", "administrator", "receptionist", "service", "sre"))):
    with db.session() as s:
        occ = occupancy(s)
        out = []
        for w in s.query(Ward):
            beds = []
            for b in s.query(Bed).filter(Bed.ward_id == w.id).order_by(Bed.id):
                a = s.get(Admission, b.current_admission) if b.current_admission else None
                beds.append({"id": b.id, "status": b.status, "admission_id": b.current_admission,
                             "patient_id": a.patient_id if a and c.role in ("nurse", "doctor") else None,
                             "since": a.admitted_at.isoformat() + "Z" if a else None})
            out.append({"id": w.id, "name": w.name, "daily_rate": w.daily_rate, **occ[w.id], "beds_detail": beds})
        return out


@app.get("/v1/occupancy", tags=["v1"])
def get_occupancy(c: Caller = Depends(require_role("nurse", "doctor", "administrator", "service", "sre", "receptionist"))):
    with db.session() as s:
        occ = occupancy(s)
        total = sum(v["beds"] for v in occ.values())
        used = sum(v["occupied"] for v in occ.values())
        return {"wards": occ, "total_beds": total, "occupied": used, "ratio": round(used / total, 3) if total else 0,
                "query": "bed-ward-service GET /v1/occupancy"}


class AdmitIn(BaseModel):
    patient_id: str
    bed_id: str
    doctor_id: str | None = None
    department: str | None = None
    reason: str | None = Field(default=None, max_length=200)


@app.post("/v1/admissions", status_code=201, tags=["v1"])
def admit(body: AdmitIn, c: Caller = Depends(require_role("nurse", "doctor"))):
    try:
        with db.session() as s:
            if s.query(Admission).filter(Admission.patient_id == body.patient_id, Admission.status == "admitted").count():
                raise AppError("DB_CONFLICT", "Patient is already admitted", 409)
            bed = s.get(Bed, body.bed_id)
            if not bed:
                raise NotFound("bed")
            if bed.status != "free":
                raise AppError("DB_CONFLICT", f"Bed {bed.id} is {bed.status}", 409)
            a = Admission(id="AD-" + uuid.uuid4().hex[:6].upper(), patient_id=body.patient_id, bed_id=bed.id,
                          ward_id=bed.ward_id, doctor_id=body.doctor_id, department=body.department, reason=body.reason)
            s.add(a)
            bed.status, bed.current_admission = "occupied", a.id
            s.flush()
            audit(s, Audit, c, "write.admission", "admissions", patient_id=body.patient_id)
            publish(s, Outbox, "PatientAdmitted", {"admission_id": a.id, "bed_id": bed.id, "ward": bed.ward_id,
                                                   "patient_id": body.patient_id, "doctor_id": body.doctor_id,
                                                   "department": body.department}, patient_id=body.patient_id)
            occupancy(s)
            return {"id": a.id, "bed_id": bed.id, "ward_id": bed.ward_id, "status": "admitted"}
    except IntegrityError:
        raise AppError("DB_CONFLICT", "Bed was just taken", 409)


class TransferIn(BaseModel):
    to_bed_id: str


@app.post("/v1/admissions/{aid}/transfer", tags=["v1"])
def transfer(aid: str, body: TransferIn, c: Caller = Depends(require_role("nurse", "doctor"))):
    with db.session() as s:
        a = s.get(Admission, aid)
        if not a or a.status != "admitted":
            raise NotFound("active admission")
        new = s.get(Bed, body.to_bed_id)
        if not new or new.status != "free":
            raise AppError("DB_CONFLICT", "Target bed not free", 409)
        old = s.get(Bed, a.bed_id)
        old.status, old.current_admission = "cleaning", None
        s.flush()
        new.status, new.current_admission = "occupied", a.id
        a.bed_id, a.ward_id = new.id, new.ward_id
        audit(s, Audit, c, "write.transfer", "admissions", patient_id=a.patient_id)
        occupancy(s)
        return {"id": a.id, "bed_id": new.id}


class DischargeIn(BaseModel):
    reason: str = Field(default="discharged", pattern="^(discharged|cancelled|transferred_out|deceased)$")


@app.post("/v1/admissions/{aid}/discharge", tags=["v1"])
def discharge(aid: str, body: DischargeIn | None = None, c: Caller = Depends(require_role("nurse", "doctor"))):
    body = body or DischargeIn()
    with db.session() as s:
        a = s.get(Admission, aid)
        if not a or a.status != "admitted":
            raise NotFound("active admission")
        a.status, a.discharged_at = "discharged" if body.reason != "cancelled" else "cancelled", utcnow()
        bed = s.get(Bed, a.bed_id)
        bed.status, bed.current_admission = "cleaning", None
        days = 0 if body.reason == "cancelled" else max(1, math.ceil((a.discharged_at - a.admitted_at).total_seconds() / 86400))
        audit(s, Audit, c, "write.discharge", "admissions", patient_id=a.patient_id)
        publish(s, Outbox, "PatientDischarged", {"admission_id": a.id, "bed_id": bed.id, "ward": a.ward_id, "days": days,
                                                 "reason": body.reason, "patient_id": a.patient_id}, patient_id=a.patient_id)
        occupancy(s)
        return {"id": a.id, "status": a.status, "days": days}


@app.put("/v1/beds/{bed_id}", tags=["v1"])
def set_bed(bed_id: str, body: dict, c: Caller = Depends(require_role("nurse", "administrator"))):
    status = body.get("status")
    if status not in ("free", "cleaning", "blocked"):
        raise AppError("VALIDATION_ERROR", "status must be free, cleaning or blocked", 422)
    with db.session() as s:
        b = s.get(Bed, bed_id)
        if not b:
            raise NotFound("bed")
        if b.status == "occupied":
            raise AppError("DB_CONFLICT", "Bed is occupied; discharge or transfer first", 409)
        b.status = status
        audit(s, Audit, c, "write.bed", "beds")
        occupancy(s)
        return {"id": b.id, "status": b.status}


@app.get("/v1/admissions", tags=["v1"])
def admissions(status: str | None = "admitted", patient_id: str | None = None,
               c: Caller = Depends(require_role("nurse", "doctor", "billing_officer", "administrator", "service"))):
    with db.session() as s:
        q = s.query(Admission)
        if status:
            q = q.filter(Admission.status == status)
        if patient_id:
            q = q.filter(Admission.patient_id == patient_id)
        return [{"id": a.id, "patient_id": a.patient_id, "bed_id": a.bed_id, "ward_id": a.ward_id, "status": a.status,
                 "doctor_id": a.doctor_id, "department": a.department,
                 "admitted_at": a.admitted_at.isoformat() + "Z",
                 "discharged_at": a.discharged_at.isoformat() + "Z" if a.discharged_at else None}
                for a in q.order_by(Admission.admitted_at.desc()).limit(100)]
