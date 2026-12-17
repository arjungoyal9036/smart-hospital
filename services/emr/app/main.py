"""Clinical Records (EMR) Service: encounters, vitals, notes with amendment history, diagnoses, lab orders,
prescriptions and clinical summaries (draft -> doctor approval). Opens an encounter on PatientCheckedIn;
records lab result references on LabResultReady (EMR-1, EMR-2, AG-3). Every read/write of the record is
audited. Owns: encounters, vitals, notes, orders, prescriptions, summaries, admissions read-model."""
from __future__ import annotations

import uuid

from fastapi import Depends, Request
from pydantic import BaseModel, Field

from common import telemetry
from common.audit import audit
from common.auth import Caller, ensure_patient_scope, require_role
from common.db import (JSON, Column, Database, DateTime, Float, Integer, String, Text, declarative_base, platform_tables,
                       utcnow)
from common.errors import AppError, NotFound, Validation
from common.events import publish
from common.http import ServiceClient
from common.logging import log
from common.seed import load_seed
from common.service import create_service

SERVICE = "emr-service"
Base = declarative_base()
Outbox, ProcessedEvent, Audit, FailedWork = platform_tables(Base)
patients = ServiceClient("patient-service", timeout=2.0, retries=1)
DRUGS = {d["id"]: d for d in load_seed("drugs")}
TESTS = {t["code"]: t for t in load_seed("lab_tests")}


def nid(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"


class Encounter(Base):
    __tablename__ = "encounters"
    id = Column(String(12), primary_key=True)
    patient_id = Column(String(16), index=True)
    appointment_id = Column(String(12))
    admission_id = Column(String(12), index=True)
    doctor_id = Column(String(8))
    department = Column(String(40))
    status = Column(String(12), default="open", index=True)
    kind = Column(String(8), default="opd")
    complaint = Column(Text)
    diagnosis_code = Column(String(16))
    diagnosis_text = Column(Text)
    plan = Column(Text)
    triage = Column(JSON)
    opened_at = Column(DateTime, default=utcnow)
    closed_at = Column(DateTime)


class Vitals(Base):
    __tablename__ = "vitals"
    id = Column(Integer, primary_key=True, autoincrement=True)
    encounter_id = Column(String(12), index=True)
    bp_sys = Column(Integer)
    bp_dia = Column(Integer)
    hr = Column(Integer)
    rr = Column(Integer)
    temp_c = Column(Float)
    spo2 = Column(Integer)
    pain = Column(Integer)
    recorded_by_role = Column(String(32))
    recorded_at = Column(DateTime, default=utcnow)


class Note(Base):
    __tablename__ = "notes"
    id = Column(String(12), primary_key=True)
    encounter_id = Column(String(12), index=True)
    version = Column(Integer, default=1)
    text = Column(Text)
    author = Column(String(32))
    author_role = Column(String(32))
    created_at = Column(DateTime, default=utcnow)


class NoteVersion(Base):  # amendment history: previous versions are never overwritten
    __tablename__ = "note_versions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    note_id = Column(String(12), index=True)
    version = Column(Integer)
    text = Column(Text)
    author = Column(String(32))
    reason = Column(String(200))
    created_at = Column(DateTime, default=utcnow)


class LabOrder(Base):
    __tablename__ = "lab_orders"
    id = Column(String(12), primary_key=True)
    encounter_id = Column(String(12), index=True)
    patient_id = Column(String(16), index=True)
    doctor_id = Column(String(8))
    tests = Column(JSON)
    status = Column(String(16), default="ordered")
    results = Column(JSON, default=list)  # [{test, abnormal, critical, result_ref}] - references only
    ordered_at = Column(DateTime, default=utcnow)


class Prescription(Base):
    __tablename__ = "prescriptions"
    id = Column(String(12), primary_key=True)
    encounter_id = Column(String(12), index=True)
    patient_id = Column(String(16), index=True)
    doctor_id = Column(String(8))
    items = Column(JSON)
    status = Column(String(16), default="issued")
    issued_at = Column(DateTime, default=utcnow)


class Summary(Base):
    __tablename__ = "summaries"
    id = Column(String(12), primary_key=True)
    kind = Column(String(16))  # encounter | discharge
    patient_id = Column(String(16), index=True)
    encounter_id = Column(String(12))
    admission_id = Column(String(12))
    draft = Column(Text)
    sources = Column(JSON)
    final_text = Column(Text)
    status = Column(String(12), default="draft", index=True)
    ai_generated = Column(Integer, default=1)
    approved_by = Column(String(32))
    approval_ref = Column(String(40))
    created_at = Column(DateTime, default=utcnow)
    approved_at = Column(DateTime)


class Admission(Base):  # read model from bed-events
    __tablename__ = "admissions"
    id = Column(String(12), primary_key=True)
    patient_id = Column(String(16), index=True)
    bed_id = Column(String(16))
    ward = Column(String(16))
    admitted_at = Column(String(32))
    discharged_at = Column(String(32))


db = Database(SERVICE)
Base.metadata.create_all(db.engine)


# ----------------------------------------------------------------------------- event handlers
def on_checked_in(s, e):
    d = e["data"]
    if s.query(Encounter).filter(Encounter.appointment_id == d["appointment_id"]).count():
        return
    pid = _pid_from_event(e, d)
    s.add(Encounter(id=nid("E"), patient_id=pid, appointment_id=d["appointment_id"], doctor_id=d.get("doctor_id"),
                    department=d.get("department"), kind="opd"))


def _pid_from_event(e, d):
    # events carry patient_ref only; the appointment id lets us resolve the patient through the producer's API
    if d.get("patient_id"):
        return d["patient_id"]
    appt = ServiceClient("appointment-service").get(f"/v1/appointments/{d['appointment_id']}")
    return appt["patient_id"]


def on_lab_result(s, e):
    d = e["data"]
    o = s.get(LabOrder, d["order_id"])
    if not o:
        return
    res = [r for r in (o.results or []) if r["test"] != d["test"]]
    res.append({"test": d["test"], "abnormal": d.get("abnormal"), "critical": d.get("critical", False),
                "result_ref": d["result_ref"]})
    o.results = res
    o.status = "resulted" if len(res) >= len(o.tests or []) else "partial"


def on_dispensed(s, e):
    p = s.get(Prescription, e["data"]["prescription_id"])
    if p:
        p.status = "dispensed"


def on_admitted(s, e):
    d = e["data"]
    s.merge(Admission(id=d["admission_id"], patient_id=d["patient_id"], bed_id=d.get("bed_id"), ward=d.get("ward"),
                      admitted_at=e["occurred_at"]))
    if not s.query(Encounter).filter(Encounter.admission_id == d["admission_id"]).count():
        s.add(Encounter(id=nid("E"), patient_id=d["patient_id"], admission_id=d["admission_id"], kind="ipd",
                        doctor_id=d.get("doctor_id"), department=d.get("department")))


def on_discharged(s, e):
    a = s.get(Admission, e["data"]["admission_id"])
    if a:
        a.discharged_at = e["occurred_at"]


app = create_service(SERVICE, title="Clinical Records (EMR) Service", db=db, Outbox=Outbox, ProcessedEvent=ProcessedEvent,
                     FailedWork=FailedWork,
                     consumers={"appointment-events": {"PatientCheckedIn": on_checked_in},
                                "lab-events": {"LabResultReady": on_lab_result},
                                "pharmacy-events": {"MedicationDispensed": on_dispensed},
                                "bed-events": {"PatientAdmitted": on_admitted, "PatientDischarged": on_discharged},
                                "patient-events": {}},
                     description="Encounters, vitals, notes, orders, prescriptions and clinical summaries.")

CLIN = ("doctor", "nurse")


def _enc(s, eid) -> Encounter:
    e = s.get(Encounter, eid)
    if not e:
        raise NotFound("encounter")
    return e


def _allergies(pid):
    try:
        return {"status": "ok", "items": patients.get(f"/v1/patients/{pid}").get("allergies", [])}
    except AppError:
        return {"status": "unavailable", "items": []}  # degrade: the UI shows a warning banner


def enc_view(s, e: Encounter, full=True, with_allergies=True):
    out = {"id": e.id, "patient_id": e.patient_id, "appointment_id": e.appointment_id, "admission_id": e.admission_id,
           "doctor_id": e.doctor_id, "department": e.department, "status": e.status, "kind": e.kind,
           "complaint": e.complaint, "diagnosis": {"code": e.diagnosis_code, "text": e.diagnosis_text}, "plan": e.plan,
           "triage": e.triage, "opened_at": e.opened_at.isoformat() + "Z",
           "closed_at": e.closed_at.isoformat() + "Z" if e.closed_at else None}
    if not full:
        return out
    out["vitals"] = [{"id": v.id, "bp": f"{v.bp_sys}/{v.bp_dia}" if v.bp_sys else None, "bp_sys": v.bp_sys, "bp_dia": v.bp_dia,
                      "hr": v.hr, "rr": v.rr, "temp_c": v.temp_c, "spo2": v.spo2, "pain": v.pain,
                      "at": v.recorded_at.isoformat() + "Z", "by": v.recorded_by_role}
                     for v in s.query(Vitals).filter(Vitals.encounter_id == e.id).order_by(Vitals.id)]
    out["notes"] = [{"id": n.id, "version": n.version, "text": n.text, "author_role": n.author_role,
                     "at": n.created_at.isoformat() + "Z"} for n in s.query(Note).filter(Note.encounter_id == e.id)]
    out["orders"] = [{"id": o.id, "tests": o.tests, "status": o.status, "results": o.results,
                      "at": o.ordered_at.isoformat() + "Z"} for o in s.query(LabOrder).filter(LabOrder.encounter_id == e.id)]
    out["prescriptions"] = [{"id": p.id, "items": p.items, "status": p.status, "at": p.issued_at.isoformat() + "Z"}
                            for p in s.query(Prescription).filter(Prescription.encounter_id == e.id)]
    out["summaries"] = [{"id": x.id, "kind": x.kind, "status": x.status} for x in
                        s.query(Summary).filter(Summary.encounter_id == e.id)]
    if with_allergies:
        out["allergies"] = _allergies(e.patient_id)
    return out


class EncounterIn(BaseModel):
    patient_id: str
    appointment_id: str | None = None
    complaint: str | None = Field(default=None, max_length=2000)
    department: str | None = None


@app.post("/v1/encounters", status_code=201, tags=["v1"])
def open_encounter(body: EncounterIn, c: Caller = Depends(require_role(*CLIN))):
    with db.session() as s:
        e = Encounter(id=nid("E"), patient_id=body.patient_id, appointment_id=body.appointment_id,
                      doctor_id=c.claims.get("did"), complaint=body.complaint, department=body.department)
        s.add(e)
        s.flush()
        audit(s, Audit, c, "write.encounter", "encounters", patient_id=body.patient_id)
        return enc_view(s, e, full=False)


@app.get("/v1/encounters", tags=["v1"])
def list_encounters(patient_id: str | None = None, status: str | None = None, mine: bool = False,
                    c: Caller = Depends(require_role("doctor", "nurse", "service"))):
    with db.session() as s:
        q = s.query(Encounter)
        if patient_id:
            q = q.filter(Encounter.patient_id == patient_id)
        if status:
            q = q.filter(Encounter.status == status)
        if mine and c.claims.get("did"):
            q = q.filter((Encounter.doctor_id == c.claims["did"]) | (Encounter.doctor_id.is_(None)))
        rows = q.order_by(Encounter.opened_at.desc()).limit(100).all()
        if patient_id:
            audit(s, Audit, c, "read.encounters", "encounters", patient_id=patient_id)
        return [enc_view(s, e, full=False) for e in rows]


@app.get("/v1/encounters/{eid}", tags=["v1"])
def get_encounter(eid: str, c: Caller = Depends(require_role("doctor", "nurse", "service"))):
    with db.session() as s:
        e = _enc(s, eid)
        audit(s, Audit, c, "read.encounter", "encounters", patient_id=e.patient_id)
        return enc_view(s, e)


class TriageIn(BaseModel):
    urgency: str
    department: str | None = None
    red_flag: bool = False
    source: str = "triage-agent"


@app.post("/v1/encounters/{eid}/triage", tags=["v1"])
def save_triage(eid: str, body: TriageIn, c: Caller = Depends(require_role("nurse", "doctor"))):
    """create_triage_note tool: stores the AI suggestion labelled as AI-generated with the nurse's decision."""
    with db.session() as s:
        e = _enc(s, eid)
        e.triage = {**body.model_dump(), "ai_generated": True, "accepted_by_role": c.role, "at": utcnow().isoformat() + "Z"}
        audit(s, Audit, c, "write.triage", "encounters", patient_id=e.patient_id)
        return {"status": "saved"}


class VitalsIn(BaseModel):
    bp_sys: int | None = Field(default=None, ge=40, le=300)
    bp_dia: int | None = Field(default=None, ge=20, le=200)
    hr: int | None = Field(default=None, ge=20, le=250)
    rr: int | None = Field(default=None, ge=4, le=80)
    temp_c: float | None = Field(default=None, ge=30, le=45)
    spo2: int | None = Field(default=None, ge=50, le=100)
    pain: int | None = Field(default=None, ge=0, le=10)


@app.post("/v1/encounters/{eid}/vitals", status_code=201, tags=["v1"])
def add_vitals(eid: str, body: VitalsIn, c: Caller = Depends(require_role(*CLIN))):
    with db.session() as s:
        e = _enc(s, eid)
        s.add(Vitals(encounter_id=eid, recorded_by_role=c.role, **body.model_dump()))
        audit(s, Audit, c, "write.vitals", "vitals", patient_id=e.patient_id)
    return {"status": "recorded"}


@app.get("/v1/patients/{pid}/vitals/latest", tags=["v1"])
def latest_vitals(pid: str, c: Caller = Depends(require_role(*CLIN))):
    with db.session() as s:
        ids = [e.id for e in s.query(Encounter.id).filter(Encounter.patient_id == pid)]
        v = s.query(Vitals).filter(Vitals.encounter_id.in_(ids)).order_by(Vitals.id.desc()).first() if ids else None
        audit(s, Audit, c, "read.vitals", "vitals", patient_id=pid)
        if not v:
            return {}
        return {"bp_sys": v.bp_sys, "bp_dia": v.bp_dia, "hr": v.hr, "rr": v.rr, "temp_c": v.temp_c, "spo2": v.spo2,
                "pain": v.pain, "at": v.recorded_at.isoformat() + "Z"}


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


class AmendIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    reason: str = Field(min_length=3, max_length=200)


@app.post("/v1/encounters/{eid}/notes", status_code=201, tags=["v1"])
def add_note(eid: str, body: NoteIn, c: Caller = Depends(require_role(*CLIN))):
    with db.session() as s:
        e = _enc(s, eid)
        n = Note(id=nid("N"), encounter_id=eid, text=body.text, author=c.user_id, author_role=c.role)
        s.add(n)
        s.add(NoteVersion(note_id=n.id, version=1, text=body.text, author=c.user_id, reason="created"))
        audit(s, Audit, c, "write.note", "notes", patient_id=e.patient_id)
        return {"id": n.id, "version": 1}


@app.put("/v1/notes/{note_id}", tags=["v1"])
def amend_note(note_id: str, body: AmendIn, c: Caller = Depends(require_role("doctor"))):
    with db.session() as s:
        n = s.get(Note, note_id)
        if not n:
            raise NotFound("note")
        n.version += 1
        n.text = body.text
        s.add(NoteVersion(note_id=n.id, version=n.version, text=body.text, author=c.user_id, reason=body.reason))
        e = _enc(s, n.encounter_id)
        audit(s, Audit, c, "write.note_amend", "notes", patient_id=e.patient_id)
        return {"id": n.id, "version": n.version}


@app.get("/v1/notes/{note_id}/history", tags=["v1"])
def note_history(note_id: str, c: Caller = Depends(require_role("doctor"))):
    with db.session() as s:
        n = s.get(Note, note_id)
        e = s.get(Encounter, n.encounter_id) if n else None
        audit(s, Audit, c, "read.note_history", "notes", patient_id=e.patient_id if e else None)
        return [{"version": v.version, "text": v.text, "reason": v.reason, "at": v.created_at.isoformat() + "Z"}
                for v in s.query(NoteVersion).filter(NoteVersion.note_id == note_id).order_by(NoteVersion.version)]


class DiagnosisIn(BaseModel):
    code: str = Field(min_length=1, max_length=16)
    text: str = Field(min_length=1, max_length=500)
    plan: str | None = Field(default=None, max_length=4000)
    complaint: str | None = Field(default=None, max_length=2000)


@app.put("/v1/encounters/{eid}/diagnosis", tags=["v1"])
def set_diagnosis(eid: str, body: DiagnosisIn, c: Caller = Depends(require_role("doctor"))):
    with db.session() as s:
        e = _enc(s, eid)
        e.diagnosis_code, e.diagnosis_text, e.plan = body.code, body.text, body.plan
        if body.complaint:
            e.complaint = body.complaint
        audit(s, Audit, c, "write.diagnosis", "encounters", patient_id=e.patient_id)
    return {"status": "saved"}


class OrderIn(BaseModel):
    tests: list[str] = Field(min_length=1, max_length=10)


@app.post("/v1/encounters/{eid}/orders", status_code=201, tags=["v1"])
def order_tests(eid: str, body: OrderIn, c: Caller = Depends(require_role("doctor"))):
    unknown = [t for t in body.tests if t not in TESTS]
    if unknown:
        raise Validation(f"unknown tests: {', '.join(unknown)}")
    with db.session() as s:
        e = _enc(s, eid)
        o = LabOrder(id=nid("LO"), encounter_id=eid, patient_id=e.patient_id, doctor_id=c.claims.get("did") or e.doctor_id,
                     tests=body.tests)
        s.add(o)
        audit(s, Audit, c, "write.lab_order", "lab_orders", patient_id=e.patient_id)
        publish(s, Outbox, "LabOrdered", {"order_id": o.id, "tests": body.tests, "encounter_id": eid,
                                          "patient_id": e.patient_id, "doctor_id": o.doctor_id}, patient_id=e.patient_id)
        return {"id": o.id, "tests": body.tests, "status": "ordered"}


class RxItem(BaseModel):
    drug_id: str
    dose_mg: float = Field(gt=0)
    frequency_per_day: int = Field(ge=1, le=6)
    days: int = Field(ge=1, le=90)
    quantity: int | None = Field(default=None, ge=1, le=1000)


class RxIn(BaseModel):
    encounter_id: str
    items: list[RxItem] = Field(min_length=1, max_length=10)


@app.post("/v1/prescriptions", status_code=201, tags=["v1"])
def prescribe(body: RxIn, c: Caller = Depends(require_role("doctor"))):
    items = []
    for it in body.items:
        d = DRUGS.get(it.drug_id)
        if not d:
            raise Validation(f"unknown drug {it.drug_id}")
        qty = it.quantity or it.frequency_per_day * it.days
        items.append({**it.model_dump(), "quantity": qty, "drug_name": d["name"], "drug_class": d["drug_class"]})
    with db.session() as s:
        e = _enc(s, body.encounter_id)
        p = Prescription(id=nid("RX"), encounter_id=e.id, patient_id=e.patient_id, doctor_id=c.claims.get("did"), items=items)
        s.add(p)
        audit(s, Audit, c, "write.prescription", "prescriptions", patient_id=e.patient_id)
        publish(s, Outbox, "PrescriptionIssued",
                {"prescription_id": p.id, "patient_id": e.patient_id, "encounter_id": e.id,
                 "items": [{"drug_id": i["drug_id"], "dose_mg": i["dose_mg"], "frequency_per_day": i["frequency_per_day"],
                            "days": i["days"], "quantity": i["quantity"]} for i in items]}, patient_id=e.patient_id)
    telemetry.counter("sh.prescriptions.issued", service=SERVICE)
    return {"id": p.id, "items": items, "status": "issued"}


@app.get("/v1/prescriptions/{rx_id}", tags=["v1"])
def get_prescription(rx_id: str, c: Caller = Depends(require_role("doctor", "pharmacist", "service"))):
    with db.session() as s:
        p = s.get(Prescription, rx_id)
        if not p:
            raise NotFound("prescription")
        audit(s, Audit, c, "read.prescription", "prescriptions", patient_id=p.patient_id)
        return {"id": p.id, "patient_id": p.patient_id, "encounter_id": p.encounter_id, "items": p.items, "status": p.status}


@app.post("/v1/encounters/{eid}/close", tags=["v1"])
def close_encounter(eid: str, c: Caller = Depends(require_role("doctor"))):
    with db.session() as s:
        e = _enc(s, eid)
        if e.status == "closed":
            raise AppError("INVALID_STATE", "already closed", 409)
        e.status, e.closed_at = "closed", utcnow()
        services = ["consultation"] if e.kind == "opd" else ["inpatient_round"]
        audit(s, Audit, c, "write.encounter_close", "encounters", patient_id=e.patient_id)
        publish(s, Outbox, "EncounterClosed", {"encounter_id": eid, "patient_id": e.patient_id, "services": services,
                                               "department": e.department, "doctor_id": e.doctor_id,
                                               "admission_id": e.admission_id}, patient_id=e.patient_id)
        return {"status": "closed"}


# ----------------------------------------------------------------------------- summaries (AG-3, L2)
@app.get("/v1/summary-sources", tags=["v1"])
def summary_sources(encounter_id: str | None = None, admission_id: str | None = None,
                    c: Caller = Depends(require_role("doctor", "service"))):
    """Structured record used by the Clinical Documentation Agent. Each fact carries a source id so the
    draft can cite it (grounding check)."""
    with db.session() as s:
        encs = []
        if encounter_id:
            encs = [_enc(s, encounter_id)]
        elif admission_id:
            encs = s.query(Encounter).filter(Encounter.admission_id == admission_id).all()
            adm = s.get(Admission, admission_id)
            if not encs and not adm:
                raise NotFound("admission")
        else:
            raise Validation("encounter_id or admission_id required")
        facts = []
        pid = encs[0].patient_id if encs else s.get(Admission, admission_id).patient_id
        if admission_id:
            adm = s.get(Admission, admission_id)
            if adm:
                facts.append({"source": f"admission:{adm.id}", "kind": "admission", "ward": adm.ward, "bed": adm.bed_id,
                              "admitted_at": adm.admitted_at, "discharged_at": adm.discharged_at})
        for e in encs:
            v = enc_view(s, e, with_allergies=False)
            if e.complaint:
                facts.append({"source": f"encounter:{e.id}#complaint", "kind": "complaint", "text": e.complaint})
            for vt in v["vitals"]:
                facts.append({"source": f"vitals:{vt['id']}", "kind": "vitals", **{k: vt[k] for k in ("bp", "hr", "rr", "temp_c", "spo2", "at")}})
            for n in v["notes"]:
                facts.append({"source": f"note:{n['id']}v{n['version']}", "kind": "note", "text": n["text"]})
            if e.diagnosis_code:
                facts.append({"source": f"encounter:{e.id}#diagnosis", "kind": "diagnosis", "code": e.diagnosis_code,
                              "text": e.diagnosis_text})
            if e.plan:
                facts.append({"source": f"encounter:{e.id}#plan", "kind": "plan", "text": e.plan})
            for o in v["orders"]:
                for r in o["results"] or []:
                    facts.append({"source": f"result:{r['result_ref']}", "kind": "result", "test": r["test"],
                                  "test_name": TESTS.get(r["test"], {}).get("name", r["test"]), "abnormal": r["abnormal"]})
            for p in v["prescriptions"]:
                for it in p["items"]:
                    facts.append({"source": f"prescription:{p['id']}", "kind": "medication", "drug": it["drug_name"],
                                  "dose_mg": it["dose_mg"], "frequency_per_day": it["frequency_per_day"], "days": it["days"]})
        audit(s, Audit, c, "read.record_for_summary", "encounters", patient_id=pid, purpose="summary-draft")
        return {"patient_id": pid, "facts": facts, "allergies": _allergies(pid)["items"]}


class DraftIn(BaseModel):
    kind: str = Field(pattern="^(encounter|discharge)$")
    patient_id: str
    encounter_id: str | None = None
    admission_id: str | None = None
    draft: str = Field(min_length=1, max_length=12000)
    sources: list[str] = []
    approval_ref: str | None = None


@app.post("/v1/summaries/draft", status_code=201, tags=["v1"])
def save_summary_draft(body: DraftIn, c: Caller = Depends(require_role("doctor", "service"))):
    with db.session() as s:
        x = Summary(id=nid("S"), **body.model_dump())
        s.add(x)
        audit(s, Audit, c, "write.summary_draft", "summaries", patient_id=body.patient_id)
        return {"id": x.id, "status": "draft"}


class ApproveIn(BaseModel):
    final_text: str = Field(min_length=1, max_length=12000)
    decision: str = Field(default="approved", pattern="^(approved|rejected)$")


@app.post("/v1/summaries/{sid}/decision", tags=["v1"])
def decide_summary(sid: str, body: ApproveIn, c: Caller = Depends(require_role("doctor"))):
    """Doctor edits and approves (or rejects) before the summary is saved as final (L2)."""
    with db.session() as s:
        x = s.get(Summary, sid)
        if not x:
            raise NotFound("summary")
        if x.status != "draft":
            raise AppError("INVALID_STATE", "summary already decided", 409)
        x.status = body.decision
        x.final_text = body.final_text if body.decision == "approved" else None
        x.approved_by, x.approved_at = c.user_id, utcnow()
        audit(s, Audit, c, f"write.summary_{body.decision}", "summaries", patient_id=x.patient_id)
        log("summary.decided", decision=body.decision, kind=x.kind)
        return {"id": x.id, "status": x.status}


@app.get("/v1/summaries", tags=["v1"])
def list_summaries(request: Request, patient_id: str | None = None, status: str | None = None,
                   admission_id: str | None = None,
                   c: Caller = Depends(require_role("doctor", "patient", "billing_officer", "service"))):
    if c.role == "patient":
        patient_id, status = c.patient_id, "approved"  # patient sees approved summaries only (R summary O)
    with db.session() as s:
        q = s.query(Summary)
        if patient_id:
            q = q.filter(Summary.patient_id == patient_id)
        if status:
            q = q.filter(Summary.status == status)
        if admission_id:
            q = q.filter(Summary.admission_id == admission_id)
        rows = q.order_by(Summary.created_at.desc()).limit(50).all()
        if c.role == "billing_officer":  # billing needs existence/status for claim documents, not content
            return [{"id": x.id, "kind": x.kind, "status": x.status, "admission_id": x.admission_id} for x in rows]
        if patient_id:
            audit(s, Audit, c, "read.summaries", "summaries", patient_id=patient_id)
        return [{"id": x.id, "kind": x.kind, "patient_id": x.patient_id, "encounter_id": x.encounter_id,
                 "admission_id": x.admission_id, "status": x.status, "draft": x.draft if c.role != "patient" else None,
                 "final_text": x.final_text, "sources": x.sources, "ai_generated": bool(x.ai_generated),
                 "created_at": x.created_at.isoformat() + "Z"} for x in rows]


@app.get("/v1/patients/{pid}/record", tags=["v1"])
def patient_record(pid: str, request: Request, c: Caller = Depends(require_role("doctor", "nurse", "patient", "pharmacist"))):
    ensure_patient_scope(request, c, pid)
    with db.session() as s:
        encs = s.query(Encounter).filter(Encounter.patient_id == pid).order_by(Encounter.opened_at.desc()).limit(20).all()
        audit(s, Audit, c, "read.record", "encounters", patient_id=pid)
        if c.role == "patient":
            sums = s.query(Summary).filter(Summary.patient_id == pid, Summary.status == "approved").all()
            return {"patient_id": pid, "visits": [{"id": e.id, "department": e.department, "date": e.opened_at.isoformat()[:10],
                                                   "status": e.status} for e in encs],
                    "summaries": [{"id": x.id, "kind": x.kind, "text": x.final_text} for x in sums]}
        if c.role == "pharmacist":
            return {"patient_id": pid, "prescriptions": [{"id": p.id, "items": p.items, "status": p.status} for p in
                                                         s.query(Prescription).filter(Prescription.patient_id == pid)]}
        return {"patient_id": pid, "encounters": [enc_view(s, e, full=False) for e in encs],
                "allergies": _allergies(pid)}


@app.get("/v1/patients/{pid}/medications", tags=["v1"])
def current_medications(pid: str, c: Caller = Depends(require_role("doctor", "pharmacist", "service"))):
    with db.session() as s:
        rows = s.query(Prescription).filter(Prescription.patient_id == pid).order_by(Prescription.issued_at.desc()).limit(10).all()
        audit(s, Audit, c, "read.medications", "prescriptions", patient_id=pid)
        return [{"prescription_id": p.id, "items": p.items, "status": p.status, "issued_at": p.issued_at.isoformat() + "Z"}
                for p in rows]
