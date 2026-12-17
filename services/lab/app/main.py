"""Lab Service: consumes LabOrdered, tracks samples and results, applies reference ranges, flags abnormal
values and raises CriticalLabValueDetected immediately (LAB-1). Tracks critical-value delivery and
acknowledgement (status sent / acknowledged / late) and holds patient-facing explanations that are only
released after doctor approval (AG-4). Owns: orders, results, reference ranges, critical alerts."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone

from fastapi import Depends, Request
from pydantic import BaseModel, Field

from common import telemetry
from common.audit import audit
from common.auth import Caller, ensure_patient_scope, require_role
from common.config import env
from common.db import (JSON, Column, Database, DateTime, Float, Integer, String, Text, declarative_base, platform_tables,
                       utcnow)
from common.errors import AppError, NotFound, Validation
from common.events import PoisonMessage, publish
from common.logging import log
from common.privacy import patient_ref
from common.seed import load_seed
from common.service import create_service

SERVICE = "lab-service"
CRITICAL_ACK_TARGET_S = int(env("CRITICAL_ACK_TARGET_S", "900"))
Base = declarative_base()
Outbox, ProcessedEvent, Audit, FailedWork = platform_tables(Base)


class TestDef(Base):
    __tablename__ = "tests"
    code = Column(String(10), primary_key=True)
    name = Column(String(60))
    group = Column(String(20))
    unit = Column(String(16))
    ref_low = Column(Float)
    ref_high = Column(Float)
    crit_low = Column(Float)
    crit_high = Column(Float)
    price = Column(Integer)


class Order(Base):
    __tablename__ = "orders"
    id = Column(String(12), primary_key=True)
    patient_id = Column(String(16), index=True)
    doctor_id = Column(String(8))
    encounter_id = Column(String(12))
    tests = Column(JSON)
    status = Column(String(16), default="received", index=True)
    ordered_at = Column(DateTime)
    received_at = Column(DateTime, default=utcnow)
    sample_at = Column(DateTime)


class Result(Base):
    __tablename__ = "results"
    id = Column(String(12), primary_key=True)
    order_id = Column(String(12), index=True)
    patient_id = Column(String(16), index=True)
    test = Column(String(10))
    value = Column(Float)
    unit = Column(String(16))
    flag = Column(String(16))  # normal | low | high | critical_low | critical_high
    entered_at = Column(DateTime, default=utcnow)
    entered_by = Column(String(32))


class CriticalAlert(Base):
    __tablename__ = "critical_alerts"
    id = Column(String(12), primary_key=True)
    order_id = Column(String(12))
    result_id = Column(String(12))
    patient_id = Column(String(16), index=True)
    doctor_id = Column(String(8))
    test = Column(String(10))
    status = Column(String(16), default="detected", index=True)  # detected -> sent -> acknowledged | late
    detected_at = Column(DateTime, default=utcnow)
    notified_at = Column(DateTime)
    acknowledged_at = Column(DateTime)


class Explanation(Base):
    __tablename__ = "explanations"
    id = Column(String(12), primary_key=True)
    order_id = Column(String(12), index=True)
    patient_id = Column(String(16), index=True)
    draft = Column(Text)
    sources = Column(JSON)
    final_text = Column(Text)
    status = Column(String(12), default="draft")
    ai_generated = Column(Integer, default=1)
    released_at = Column(DateTime)
    approval_ref = Column(String(40))


db = Database(SERVICE)
Base.metadata.create_all(db.engine)
with db.session() as _s:
    if not _s.query(TestDef).count():
        for t in load_seed("lab_tests"):
            _s.add(TestDef(**t))


def flag_value(t: TestDef, v: float) -> str:
    if t.crit_low is not None and v <= t.crit_low:
        return "critical_low"
    if t.crit_high is not None and v >= t.crit_high:
        return "critical_high"
    if t.ref_low is not None and v < t.ref_low:
        return "low"
    if t.ref_high is not None and v > t.ref_high:
        return "high"
    return "normal"


def on_lab_ordered(s, e):
    d = e["data"]
    if not isinstance(d.get("tests"), list) or not d.get("order_id"):
        raise PoisonMessage("LabOrdered without tests/order_id")
    if s.get(Order, d["order_id"]):
        return
    occurred = datetime.fromisoformat(e["occurred_at"].replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)
    s.add(Order(id=d["order_id"], patient_id=d.get("patient_id"), doctor_id=d.get("doctor_id"),
                encounter_id=d.get("encounter_id"), tests=d["tests"], ordered_at=occurred))


TARGET = {"critical_ack_s": CRITICAL_ACK_TARGET_S}


def late_checker():
    """Critical values not acknowledged within the target become 'late' (alert: Critical lab alert late)."""
    while True:
        try:
            now = utcnow()
            with db.session() as s:
                for a in s.query(CriticalAlert).filter(CriticalAlert.status.in_(["detected", "sent"])):
                    if (now - a.detected_at).total_seconds() > TARGET["critical_ack_s"]:
                        a.status = "late"
                        telemetry.counter("sh.lab.critical_alerts", status="late")
                        log("critical.ack_late", "CRITICAL", error_code="CRITICAL_ACK_LATE", alert_id=a.id,
                            patient_ref=patient_ref(a.patient_id), test=a.test)
        except Exception as exc:
            log("critical.check_failed", "ERROR", exception=type(exc).__name__)
        time.sleep(10)


app = create_service(SERVICE, title="Lab Service", db=db, Outbox=Outbox, ProcessedEvent=ProcessedEvent, FailedWork=FailedWork,
                     consumers={"emr-events": {"LabOrdered": on_lab_ordered}}, background=[late_checker],
                     description="Lab orders, samples, results, reference ranges and critical values.")


@app.post("/admin/critical-target", tags=["admin"])
def set_critical_target(body: dict, c: Caller = Depends(require_role("sre", "administrator"))):
    """Alert-coverage exercise: shorten the acknowledgement target so *Critical lab alert late* can be tested."""
    TARGET["critical_ack_s"] = int(body.get("seconds", CRITICAL_ACK_TARGET_S))
    log("config.changed", "WARNING", setting="critical_ack_target_s", value=TARGET["critical_ack_s"])
    return TARGET


LAB = ("lab_technician",)


def order_view(s, o: Order, include_values=True):
    res = s.query(Result).filter(Result.order_id == o.id).all()
    tests = {t.code: t for t in s.query(TestDef).filter(TestDef.code.in_(o.tests or []))}
    return {"id": o.id, "patient_id": o.patient_id, "doctor_id": o.doctor_id, "encounter_id": o.encounter_id,
            "tests": [{"code": c, "name": tests[c].name if c in tests else c} for c in (o.tests or [])],
            "status": o.status, "ordered_at": o.ordered_at.isoformat() + "Z" if o.ordered_at else None,
            "results": [{"id": r.id, "test": r.test, "name": tests[r.test].name if r.test in tests else r.test,
                         "value": r.value if include_values else None, "unit": r.unit, "flag": r.flag,
                         "ref": [tests[r.test].ref_low, tests[r.test].ref_high] if r.test in tests else None,
                         "at": r.entered_at.isoformat() + "Z"} for r in res]}


@app.get("/v1/lab/tests", tags=["v1"])
def catalogue(c: Caller = Depends(require_role("doctor", "lab_technician", "nurse", "service", "billing_officer"))):
    with db.session() as s:
        return [{"code": t.code, "name": t.name, "group": t.group, "unit": t.unit, "ref_low": t.ref_low, "ref_high": t.ref_high,
                 "crit_low": t.crit_low, "crit_high": t.crit_high, "price": t.price} for t in s.query(TestDef)]


@app.get("/v1/lab/reference/{code}", tags=["v1"])
def reference(code: str, c: Caller = Depends(require_role("doctor", "lab_technician", "service"))):
    with db.session() as s:
        t = s.get(TestDef, code)
        if not t:
            raise NotFound("test")
        return {"code": t.code, "name": t.name, "unit": t.unit, "ref_low": t.ref_low, "ref_high": t.ref_high,
                "crit_low": t.crit_low, "crit_high": t.crit_high, "source": f"lab-service reference range {t.code}"}


@app.get("/v1/lab/orders", tags=["v1"])
def orders(status: str | None = None, patient_id: str | None = None,
           c: Caller = Depends(require_role("lab_technician", "doctor", "service"))):
    with db.session() as s:
        q = s.query(Order)
        if status:
            q = q.filter(Order.status.in_(status.split(",")))
        if patient_id:
            q = q.filter(Order.patient_id == patient_id)
        rows = q.order_by(Order.received_at.desc()).limit(100).all()
        audit(s, Audit, c, "read.lab_orders", "orders", patient_id=patient_id,
              purpose=None if patient_id else f"worklist:{len(rows)}")
        return [order_view(s, o) for o in rows]


@app.get("/v1/lab/orders/{oid}", tags=["v1"])
def get_order(oid: str, c: Caller = Depends(require_role("lab_technician", "doctor", "service"))):
    with db.session() as s:
        o = s.get(Order, oid)
        if not o:
            raise NotFound("order")
        audit(s, Audit, c, "read.lab_order", "orders", patient_id=o.patient_id)
        return order_view(s, o)


@app.post("/v1/lab/orders/{oid}/sample", tags=["v1"])
def sample(oid: str, c: Caller = Depends(require_role(*LAB))):
    with db.session() as s:
        o = s.get(Order, oid)
        if not o:
            raise NotFound("order")
        o.status, o.sample_at = "in_progress", utcnow()
        audit(s, Audit, c, "write.sample", "orders", patient_id=o.patient_id)
    return {"status": "in_progress"}


class ResultItem(BaseModel):
    test: str
    value: float


class ResultsIn(BaseModel):
    results: list[ResultItem] = Field(min_length=1, max_length=20)


@app.post("/v1/lab/orders/{oid}/results", status_code=201, tags=["v1"])
def enter_results(oid: str, body: ResultsIn, c: Caller = Depends(require_role(*LAB))):
    out = []
    with db.session() as s:
        o = s.get(Order, oid)
        if not o:
            raise NotFound("order")
        for item in body.results:
            if item.test not in (o.tests or []):
                raise Validation(f"{item.test} was not ordered")
            t = s.get(TestDef, item.test)
            fl = flag_value(t, item.value)
            r = Result(id="R-" + uuid.uuid4().hex[:6].upper(), order_id=oid, patient_id=o.patient_id, test=t.code,
                       value=item.value, unit=t.unit, flag=fl, entered_by=c.user_id)
            s.add(r)
            abnormal, critical = fl != "normal", fl.startswith("critical")
            publish(s, Outbox, "LabResultReady", {"order_id": oid, "result_ref": r.id, "test": t.code, "test_group": t.group,
                                                  "abnormal": abnormal, "critical": critical, "patient_id": o.patient_id,
                                                  "doctor_id": o.doctor_id, "price": t.price}, patient_id=o.patient_id)
            if critical:
                ca = CriticalAlert(id="CA-" + uuid.uuid4().hex[:6].upper(), order_id=oid, result_id=r.id,
                                   patient_id=o.patient_id, doctor_id=o.doctor_id, test=t.code)
                s.add(ca)
                publish(s, Outbox, "CriticalLabValueDetected",
                        {"order_id": oid, "alert_id": ca.id, "test": t.code, "value": item.value, "unit": t.unit,
                         "flag": fl, "result_ref": r.id, "doctor_id": o.doctor_id, "patient_id": o.patient_id},
                        patient_id=o.patient_id)
                log("lab.critical.detected", "WARNING", alert_id=ca.id, test=t.code, patient_ref=patient_ref(o.patient_id))
            out.append({"id": r.id, "test": t.code, "flag": fl})
            if o.ordered_at:
                telemetry.histogram("sh.lab.turnaround_ms", (utcnow() - o.ordered_at).total_seconds() * 1000, test_group=t.group)
        done = {r.test for r in s.query(Result).filter(Result.order_id == oid)} | {x["test"] for x in out}
        o.status = "resulted" if done >= set(o.tests or []) else "partial"
        audit(s, Audit, c, "write.lab_result", "results", patient_id=o.patient_id)
    return {"order_id": oid, "results": out}


@app.get("/v1/lab/results/{rid}", tags=["v1"])
def get_result(rid: str, request: Request, c: Caller = Depends(require_role("doctor", "lab_technician", "patient", "service"))):
    with db.session() as s:
        r = s.get(Result, rid)
        if not r:
            raise NotFound("result")
        ensure_patient_scope(request, c, r.patient_id)
        if c.role == "patient":
            ex = s.query(Explanation).filter(Explanation.order_id == r.order_id, Explanation.status == "released").first()
            if not ex:
                raise AppError("AUTH_FORBIDDEN", "Result not yet released by your doctor", 403)
        t = s.get(TestDef, r.test)
        audit(s, Audit, c, "read.lab_result", "results", patient_id=r.patient_id)
        return {"id": r.id, "order_id": r.order_id, "patient_id": r.patient_id, "test": r.test, "name": t.name,
                "value": r.value, "unit": r.unit, "flag": r.flag, "ref_low": t.ref_low, "ref_high": t.ref_high,
                "crit_low": t.crit_low, "crit_high": t.crit_high, "at": r.entered_at.isoformat() + "Z"}


@app.get("/v1/lab/patients/{pid}/results", tags=["v1"])
def patient_results(pid: str, request: Request, c: Caller = Depends(require_role("doctor", "patient", "service"))):
    ensure_patient_scope(request, c, pid)
    with db.session() as s:
        orders_ = s.query(Order).filter(Order.patient_id == pid).order_by(Order.received_at.desc()).limit(20).all()
        audit(s, Audit, c, "read.lab_results", "results", patient_id=pid)
        out = []
        for o in orders_:
            ex = s.query(Explanation).filter(Explanation.order_id == o.id).order_by(Explanation.id.desc()).first()
            if c.role == "patient":
                if not ex or ex.status != "released":
                    out.append({"id": o.id, "status": "pending_review", "tests": o.tests})
                    continue
                v = order_view(s, o)
                v["explanation"] = {"text": ex.final_text, "ai_generated": True, "approved_by_doctor": True}
                out.append(v)
            else:
                v = order_view(s, o)
                v["explanation"] = {"id": ex.id, "status": ex.status} if ex else None
                out.append(v)
        return out


# ------------------------------------------------------------------- critical alerts (AG-4, L3)
@app.get("/v1/lab/critical", tags=["v1"])
def critical_list(status: str | None = None, c: Caller = Depends(require_role("doctor", "lab_technician", "service", "administrator"))):
    with db.session() as s:
        q = s.query(CriticalAlert)
        if status:
            q = q.filter(CriticalAlert.status.in_(status.split(",")))
        if c.role == "doctor" and c.claims.get("did"):
            q = q.filter(CriticalAlert.doctor_id == c.claims["did"])
        out = []
        for a in q.order_by(CriticalAlert.detected_at.desc()).limit(50):
            r = s.get(Result, a.result_id)
            t = s.get(TestDef, a.test)
            out.append({"id": a.id, "order_id": a.order_id, "patient_id": a.patient_id, "doctor_id": a.doctor_id,
                        "test": a.test, "name": t.name if t else a.test, "status": a.status,
                        "value": r.value if r and c.role in ("doctor", "lab_technician") else None,
                        "unit": t.unit if t else None, "flag": r.flag if r else None,
                        "detected_at": a.detected_at.isoformat() + "Z",
                        "notified_at": a.notified_at.isoformat() + "Z" if a.notified_at else None,
                        "acknowledged_at": a.acknowledged_at.isoformat() + "Z" if a.acknowledged_at else None,
                        "target_s": CRITICAL_ACK_TARGET_S})
        audit(s, Audit, c, "read.critical_alerts", "critical_alerts", purpose=f"critical-worklist:{len(out)}")
        return out


@app.post("/v1/lab/critical/{aid}/notified", tags=["v1"])
def critical_notified(aid: str, c: Caller = Depends(require_role("service", "doctor", "lab_technician"))):
    with db.session() as s:
        a = s.get(CriticalAlert, aid)
        if not a:
            raise NotFound("critical alert")
        if a.status == "detected":
            a.status, a.notified_at = "sent", utcnow()
            ms = (a.notified_at - a.detected_at).total_seconds() * 1000
            telemetry.counter("sh.lab.critical_alerts", status="sent")
            telemetry.histogram("sh.lab.critical_delivery_ms", ms)
            log("critical.notified", alert_id=aid, duration_ms=round(ms), agent=c.agent)
        return {"id": aid, "status": a.status}


@app.post("/v1/lab/critical/{aid}/ack", tags=["v1"])
def critical_ack(aid: str, c: Caller = Depends(require_role("doctor"))):
    with db.session() as s:
        a = s.get(CriticalAlert, aid)
        if not a:
            raise NotFound("critical alert")
        if a.status == "acknowledged":
            return {"id": aid, "status": a.status}
        was_late = a.status == "late"
        a.status, a.acknowledged_at = "acknowledged", utcnow()
        ms = (a.acknowledged_at - a.detected_at).total_seconds() * 1000
        telemetry.counter("sh.lab.critical_alerts", status="acknowledged")
        telemetry.histogram("sh.lab.critical_ack_ms", ms, status="late" if was_late else "on_time")
        audit(s, Audit, c, "write.critical_ack", "critical_alerts", patient_id=a.patient_id)
        log("lab.critical.acknowledged", alert_id=aid, duration_ms=round(ms), late=was_late)
        return {"id": aid, "status": "acknowledged", "ack_ms": round(ms), "within_target": ms / 1000 <= CRITICAL_ACK_TARGET_S}


# ------------------------------------------------------------------- explanations (L2)
class ExplanationDraftIn(BaseModel):
    draft: str = Field(min_length=1, max_length=4000)
    sources: list[str] = []
    approval_ref: str | None = None


@app.post("/v1/lab/orders/{oid}/explanation", status_code=201, tags=["v1"])
def save_explanation_draft(oid: str, body: ExplanationDraftIn, c: Caller = Depends(require_role("service", "doctor"))):
    with db.session() as s:
        o = s.get(Order, oid)
        if not o:
            raise NotFound("order")
        ex = Explanation(id="EX-" + uuid.uuid4().hex[:6].upper(), order_id=oid, patient_id=o.patient_id, draft=body.draft,
                         sources=body.sources, approval_ref=body.approval_ref)
        s.add(ex)
        audit(s, Audit, c, "write.explanation_draft", "explanations", patient_id=o.patient_id)
        return {"id": ex.id, "status": "draft"}


class ReleaseIn(BaseModel):
    final_text: str = Field(min_length=1, max_length=4000)
    decision: str = Field(default="approved", pattern="^(approved|rejected)$")


@app.post("/v1/lab/explanations/{exid}/decision", tags=["v1"])
def release_explanation(exid: str, body: ReleaseIn, c: Caller = Depends(require_role("doctor"))):
    with db.session() as s:
        ex = s.get(Explanation, exid)
        if not ex:
            raise NotFound("explanation")
        if body.decision == "approved":
            ex.status, ex.final_text, ex.released_at = "released", body.final_text, utcnow()
        else:
            ex.status = "rejected"
        audit(s, Audit, c, f"write.explanation_{ex.status}", "explanations", patient_id=ex.patient_id)
        return {"id": exid, "status": ex.status}
