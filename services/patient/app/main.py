"""Patient Service: registration with duplicate check and consent, demographics, contact updates (audited),
search. Publishes PatientRegistered (PAT-1, PAT-2). Owns: patients, consents, contacts."""
from __future__ import annotations

import re
import uuid

from fastapi import Depends, Request
from pydantic import BaseModel, Field, field_validator

from common.audit import audit
from common.auth import STAFF, Caller, ensure_patient_scope, require_role
from common.db import JSON, Boolean, Column, Database, DateTime, String, declarative_base, platform_tables, utcnow
from common.errors import AppError, NotFound
from common.events import publish
from common.seed import load_seed
from common.service import create_service

SERVICE = "patient-service"
Base = declarative_base()
Outbox, ProcessedEvent, Audit, FailedWork = platform_tables(Base)


class Patient(Base):
    __tablename__ = "patients"
    id = Column(String(16), primary_key=True)
    first_name = Column(String(60), nullable=False)
    last_name = Column(String(60), nullable=False)
    dob = Column(String(10), nullable=False)
    sex = Column(String(1))
    phone = Column(String(32), nullable=False)
    email = Column(String(120))
    address = Column(String(200))
    insurance_id = Column(String(40))
    insurer = Column(String(60))
    allergies = Column(JSON, default=list)
    preferred_channel = Column(String(8), default="sms")
    dedupe_key = Column(String(160), unique=True, index=True)
    created_at = Column(DateTime, default=utcnow)


class Consent(Base):
    __tablename__ = "consents"
    patient_id = Column(String(16), primary_key=True)
    treatment = Column(Boolean, default=True)
    data_processing = Column(Boolean, default=True)
    reminders = Column(Boolean, default=True)
    recorded_at = Column(DateTime, default=utcnow)


class ContactChange(Base):
    __tablename__ = "contact_history"
    id = Column(String(32), primary_key=True)
    patient_id = Column(String(16), index=True)
    fields_changed = Column(JSON)
    changed_by_role = Column(String(32))
    changed_at = Column(DateTime, default=utcnow)


db = Database(SERVICE)
Base.metadata.create_all(db.engine)


def dedupe_key(first, last, dob, phone):
    norm = lambda x: re.sub(r"[^a-z0-9]", "", (x or "").lower())  # noqa: E731
    return f"{norm(first)}|{norm(last)}|{dob}|{re.sub(r'[^0-9]', '', phone or '')[-10:]}"


def _seed():
    with db.session() as s:
        if s.query(Patient).count():
            return
        for p in load_seed("patients"):
            s.add(Patient(id=p["id"], first_name=p["first_name"], last_name=p["last_name"], dob=p["dob"], sex=p["sex"],
                          phone=p["phone"], email=p["email"], address=p["address"], insurance_id=p["insurance_id"],
                          insurer=p["insurer"], allergies=p["allergies"], preferred_channel=p["preferred_channel"],
                          dedupe_key=dedupe_key(p["first_name"], p["last_name"], p["dob"], p["phone"])))
            s.add(Consent(patient_id=p["id"], **p["consent"]))


_seed()
app = create_service(SERVICE, title="Patient Service", db=db, Outbox=Outbox, FailedWork=FailedWork,
                     description="Registration, demographics, consent and patient search.")


class ConsentIn(BaseModel):
    treatment: bool = True
    data_processing: bool
    reminders: bool = True


class PatientIn(BaseModel):
    first_name: str = Field(min_length=1, max_length=60)
    last_name: str = Field(min_length=1, max_length=60)
    dob: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    sex: str | None = Field(default=None, pattern="^[FMX]$")
    phone: str = Field(min_length=7, max_length=32)
    email: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=200)
    insurance_id: str | None = Field(default=None, max_length=40)
    insurer: str | None = None
    allergies: list[str] = []
    preferred_channel: str = Field(default="sms", pattern="^(sms|email)$")
    consent: ConsentIn

    @field_validator("consent")
    @classmethod
    def must_consent(cls, v):
        if not v.data_processing:
            raise ValueError("data processing consent is required to register")
        return v


class PatientUpdate(BaseModel):
    phone: str | None = Field(default=None, min_length=7, max_length=32)
    email: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=200)
    preferred_channel: str | None = Field(default=None, pattern="^(sms|email)$")
    allergies: list[str] | None = None


def view(p: Patient, c: Caller, consent: Consent | None = None) -> dict:
    out = {"id": p.id, "first_name": p.first_name, "last_name": p.last_name, "dob": p.dob, "sex": p.sex,
           "allergies": p.allergies or [], "preferred_channel": p.preferred_channel,
           "insured": bool(p.insurance_id), "insurer": p.insurer}
    if c.role in ("patient", "receptionist", "administrator", "doctor", "nurse", "billing_officer"):
        out.update(phone=p.phone, email=p.email, address=p.address)
    if c.role in ("patient", "billing_officer"):
        out["insurance_id"] = p.insurance_id
    elif p.insurance_id:
        out["insurance_id"] = "****" + p.insurance_id[-3:]  # masked (spec 6.1)
    if c.role in ("lab_technician", "pharmacist"):  # 'R minimal'
        out = {k: out[k] for k in ("id", "first_name", "last_name", "dob", "sex", "allergies")}
    if consent is not None:
        out["consent"] = {"treatment": consent.treatment, "data_processing": consent.data_processing,
                          "reminders": consent.reminders}
    return out


@app.post("/v1/patients", status_code=201, tags=["v1"])
def register(body: PatientIn, c: Caller = Depends(require_role("receptionist", "administrator"))):
    key = dedupe_key(body.first_name, body.last_name, body.dob, body.phone)
    with db.session() as s:
        dup = s.query(Patient).filter(Patient.dedupe_key == key).one_or_none()
        if dup:
            raise AppError("DB_CONFLICT", "A patient with the same name, date of birth and phone exists", 409,
                           existing_patient_id=dup.id)
        pid = "P-" + uuid.uuid4().hex[:6].upper()
        p = Patient(id=pid, dedupe_key=key, **body.model_dump(exclude={"consent"}))
        s.add(p)
        s.add(Consent(patient_id=pid, **body.consent.model_dump()))
        audit(s, Audit, c, "write.patient", "patients", patient_id=pid, purpose="registration")
        publish(s, Outbox, "PatientRegistered",
                {"patient_id": pid, "insured": bool(body.insurance_id), "reminders_consent": body.consent.reminders,
                 "preferred_channel": body.preferred_channel}, patient_id=pid)
    return {"id": pid, "status": "registered"}


@app.get("/v1/patients/{pid}", tags=["v1"])
def get_patient(pid: str, request: Request, c: Caller = Depends(require_role("patient", "service", *STAFF))):
    ensure_patient_scope(request, c, pid)
    with db.session() as s:
        p = s.get(Patient, pid)
        if not p:
            raise NotFound("patient")
        audit(s, Audit, c, "read.patient", "patients", patient_id=pid)
        return view(p, c, s.get(Consent, pid))


@app.get("/v1/patients/{pid}/contact", tags=["v1"])
def get_contact(pid: str, request: Request, c: Caller = Depends(require_role("patient", "receptionist", "service"))):
    """Used by the Notification Service and the Concierge Agent (get_patient_contact). Returns the channel
    and an address; callers must not log it."""
    ensure_patient_scope(request, c, pid)
    with db.session() as s:
        p = s.get(Patient, pid)
        if not p:
            raise NotFound("patient")
        consent = s.get(Consent, pid)
        audit(s, Audit, c, "read.contact", "patients", patient_id=pid, purpose="notification")
        return {"patient_id": pid, "channel": p.preferred_channel,
                "address": p.phone if p.preferred_channel == "sms" else p.email,
                "reminders_consent": bool(consent and consent.reminders), "first_name": p.first_name}


@app.put("/v1/patients/{pid}", tags=["v1"])
def update_patient(pid: str, body: PatientUpdate, request: Request,
                   c: Caller = Depends(require_role("patient", "receptionist", "administrator", "doctor", "nurse"))):
    ensure_patient_scope(request, c, pid)
    changes = body.model_dump(exclude_none=True)
    if "allergies" in changes and c.role not in ("doctor", "nurse"):
        raise AppError("AUTH_FORBIDDEN", "Only clinicians may change allergies", 403)
    with db.session() as s:
        p = s.get(Patient, pid)
        if not p:
            raise NotFound("patient")
        for k, v in changes.items():
            setattr(p, k, v)
        if "phone" in changes:
            p.dedupe_key = dedupe_key(p.first_name, p.last_name, p.dob, p.phone)
        s.add(ContactChange(id=uuid.uuid4().hex, patient_id=pid, fields_changed=sorted(changes),
                            changed_by_role=c.role))
        audit(s, Audit, c, "write.patient", "patients", patient_id=pid, purpose="contact-update")
        return view(p, c)


@app.get("/v1/patients/{pid}/history", tags=["v1"])
def contact_history(pid: str, request: Request, c: Caller = Depends(require_role("patient", "receptionist", "administrator"))):
    ensure_patient_scope(request, c, pid)
    with db.session() as s:
        rows = s.query(ContactChange).filter(ContactChange.patient_id == pid).order_by(ContactChange.changed_at.desc()).all()
        audit(s, Audit, c, "read.contact_history", "patients", patient_id=pid)
        return [{"fields": r.fields_changed, "by_role": r.changed_by_role, "at": r.changed_at.isoformat() + "Z"} for r in rows]


@app.get("/v1/patients", tags=["v1"])
def search(q: str = "", page: int = 1, page_size: int = 20,
           c: Caller = Depends(require_role(*STAFF))):
    page_size = max(1, min(page_size, 100))
    with db.session() as s:
        qry = s.query(Patient)
        if q:
            like = f"%{q}%"
            qry = qry.filter((Patient.first_name.ilike(like)) | (Patient.last_name.ilike(like)) | (Patient.id.ilike(like))
                             | (Patient.phone.ilike(like)))
        total = qry.count()
        rows = qry.order_by(Patient.id).offset((page - 1) * page_size).limit(page_size).all()
        audit(s, Audit, c, "read.patient_search", "patients", purpose="search")
        return {"items": [view(p, c) for p in rows], "page": page, "page_size": page_size, "total": total}
