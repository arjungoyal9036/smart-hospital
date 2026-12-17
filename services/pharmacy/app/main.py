"""Pharmacy and Inventory Service: consumes PrescriptionIssued into a verification queue, stores the
Pharmacy Safety Agent's review (warnings with knowledge-base citations), records the pharmacist's
decision (approve / adjust / override with reason / reject), dispenses, reduces stock and raises
StockBelowReorderLevel at the reorder level (PHA-1, AG-5). Owns: drugs, stock, queue, dispenses."""
from __future__ import annotations

import uuid

from fastapi import Depends
from pydantic import BaseModel, Field

from common import telemetry
from common.audit import audit
from common.auth import Caller, require_role
from common.db import JSON, Column, Database, DateTime, Integer, String, Text, declarative_base, platform_tables, utcnow
from common.errors import AppError, NotFound, Validation
from common.events import PoisonMessage, publish
from common.logging import log
from common.seed import load_seed
from common.service import create_service

SERVICE = "pharmacy-service"
Base = declarative_base()
Outbox, ProcessedEvent, Audit, FailedWork = platform_tables(Base)


class Drug(Base):
    __tablename__ = "drugs"
    id = Column(String(8), primary_key=True)
    name = Column(String(60))
    drug_class = Column(String(40))
    strength = Column(Integer)
    price = Column(Integer)
    stock = Column(Integer)
    reorder_level = Column(Integer)
    max_daily_mg = Column(Integer)
    category = Column(String(20))
    below_reorder = Column(Integer, default=0)


class QueueItem(Base):
    __tablename__ = "rx_queue"
    id = Column(String(12), primary_key=True)  # prescription id
    patient_id = Column(String(16), index=True)
    encounter_id = Column(String(12))
    items = Column(JSON)
    status = Column(String(20), default="pending_review", index=True)
    safety_review = Column(JSON)
    decision = Column(String(16))
    decision_reason = Column(Text)
    decided_by = Column(String(32))
    received_at = Column(DateTime, default=utcnow)
    decided_at = Column(DateTime)


class Dispense(Base):
    __tablename__ = "dispenses"
    id = Column(String(12), primary_key=True)
    prescription_id = Column(String(12), index=True)
    items = Column(JSON)
    dispensed_by = Column(String(32))
    at = Column(DateTime, default=utcnow)


db = Database(SERVICE)
Base.metadata.create_all(db.engine)
with db.session() as _s:
    if not _s.query(Drug).count():
        for d in load_seed("drugs"):
            _s.add(Drug(**d))


def on_prescription(s, e):
    d = e["data"]
    if not d.get("prescription_id") or not isinstance(d.get("items"), list):
        raise PoisonMessage("PrescriptionIssued missing prescription_id/items")
    if s.get(QueueItem, d["prescription_id"]):
        return
    items = []
    for it in d["items"]:
        drug = s.get(Drug, it["drug_id"])
        items.append({**it, "drug_name": drug.name if drug else it["drug_id"], "unit_price": drug.price if drug else 0})
    s.add(QueueItem(id=d["prescription_id"], patient_id=d.get("patient_id"), encounter_id=d.get("encounter_id"), items=items))


app = create_service(SERVICE, title="Pharmacy and Inventory Service", db=db, Outbox=Outbox, ProcessedEvent=ProcessedEvent,
                     FailedWork=FailedWork, consumers={"emr-events": {"PrescriptionIssued": on_prescription}},
                     description="Prescription verification, dispensing, stock and reorder levels.")


def qview(q: QueueItem) -> dict:
    return {"id": q.id, "patient_id": q.patient_id, "encounter_id": q.encounter_id, "items": q.items, "status": q.status,
            "safety_review": q.safety_review, "decision": q.decision, "decision_reason": q.decision_reason,
            "received_at": q.received_at.isoformat() + "Z",
            "decided_at": q.decided_at.isoformat() + "Z" if q.decided_at else None}


@app.get("/v1/pharmacy/drugs", tags=["v1"])
def drugs(c: Caller = Depends(require_role("doctor", "pharmacist", "service", "administrator"))):
    with db.session() as s:
        return [{"id": d.id, "name": d.name, "drug_class": d.drug_class, "strength": d.strength, "price": d.price,
                 "max_daily_mg": d.max_daily_mg, "in_stock": d.stock > 0} for d in s.query(Drug).order_by(Drug.name)]


@app.get("/v1/pharmacy/queue", tags=["v1"])
def queue(status: str | None = None, c: Caller = Depends(require_role("pharmacist", "service"))):
    with db.session() as s:
        q = s.query(QueueItem)
        if status:
            q = q.filter(QueueItem.status.in_(status.split(",")))
        rows = q.order_by(QueueItem.received_at.desc()).limit(100).all()
        audit(s, Audit, c, "read.rx_queue", "rx_queue", purpose=f"dispensing-worklist:{len(rows)}")
        return [qview(x) for x in rows]


@app.get("/v1/pharmacy/prescriptions/{rx}", tags=["v1"])
def get_rx(rx: str, c: Caller = Depends(require_role("pharmacist", "service", "doctor"))):
    with db.session() as s:
        q = s.get(QueueItem, rx)
        if not q:
            raise NotFound("prescription")
        audit(s, Audit, c, "read.prescription", "rx_queue", patient_id=q.patient_id)
        return qview(q)


class Warning_(BaseModel):
    type: str
    severity: str
    message: str = Field(max_length=500)
    source: str | None = None
    drugs: list[str] = []


class ReviewIn(BaseModel):
    warnings: list[Warning_] = []
    checked: list[str] = []
    agent: str = "pharmacy-safety-agent"
    ai_generated: bool = True


@app.post("/v1/pharmacy/prescriptions/{rx}/safety-review", tags=["v1"])
def attach_review(rx: str, body: ReviewIn, c: Caller = Depends(require_role("service", "pharmacist"))):
    with db.session() as s:
        q = s.get(QueueItem, rx)
        if not q:
            raise AppError("NOT_FOUND", "prescription not yet in queue", 404)
        q.safety_review = {**body.model_dump(), "at": utcnow().isoformat() + "Z"}
        if q.status == "pending_review":
            q.status = "review_ready"
        audit(s, Audit, c, "write.safety_review", "rx_queue", patient_id=q.patient_id)
        return {"status": q.status, "warnings": len(body.warnings)}


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|adjust|override|reject)$")
    reason: str | None = Field(default=None, max_length=500)
    items: list[dict] | None = None


@app.post("/v1/pharmacy/prescriptions/{rx}/decision", tags=["v1"])
def decide(rx: str, body: DecisionIn, c: Caller = Depends(require_role("pharmacist"))):
    with db.session() as s:
        q = s.get(QueueItem, rx)
        if not q:
            raise NotFound("prescription")
        if q.status in ("dispensed", "rejected"):
            raise AppError("INVALID_STATE", f"prescription already {q.status}", 409)
        warnings = (q.safety_review or {}).get("warnings", [])
        if body.decision in ("override", "adjust", "reject") and not (body.reason and len(body.reason.strip()) >= 5):
            raise Validation("a reason of at least 5 characters is required")
        if body.decision == "approve" and warnings:
            raise Validation("warnings exist: choose adjust, override (with reason) or reject")
        if body.decision == "adjust":
            if not body.items:
                raise Validation("adjusted items required")
            new_items = []
            for it in body.items:
                drug = s.get(Drug, it.get("drug_id"))
                if not drug:
                    raise Validation(f"unknown drug {it.get('drug_id')}")
                new_items.append({**it, "drug_name": drug.name, "unit_price": drug.price,
                                  "quantity": it.get("quantity") or int(it.get("frequency_per_day", 1)) * int(it.get("days", 1))})
            q.items = new_items
        q.decision, q.decision_reason, q.decided_by, q.decided_at = body.decision, body.reason, c.user_id, utcnow()
        q.status = {"approve": "approved", "adjust": "approved", "override": "approved", "reject": "rejected"}[body.decision]
        if warnings or (q.safety_review is not None):
            outcome = "rejected" if body.decision == "override" else "approved"
            telemetry.counter("sh.agent.approvals", agent="pharmacy_safety", outcome=outcome)
            try:
                from datetime import datetime
                rev_at = datetime.fromisoformat((q.safety_review or {}).get("at", "").replace("Z", ""))
                telemetry.histogram("sh.agent.approval_wait_ms", (q.decided_at - rev_at).total_seconds() * 1000,
                                    agent="pharmacy_safety")
            except Exception:
                pass
        audit(s, Audit, c, f"write.rx_{body.decision}", "rx_queue", patient_id=q.patient_id, purpose="verification")
        log("pharmacy.decision", decision=body.decision, warnings=len(warnings))
        return qview(q)


class DispenseIn(BaseModel):
    prescription_id: str


@app.post("/v1/dispense", status_code=201, tags=["v1"])
def dispense(body: DispenseIn, c: Caller = Depends(require_role("pharmacist"))):
    with db.session() as s:
        q = s.get(QueueItem, body.prescription_id)
        if not q:
            raise NotFound("prescription")
        if q.status != "approved":
            raise AppError("INVALID_STATE", "prescription must be verified before dispensing", 409)
        lines = []
        for it in q.items:
            drug = s.get(Drug, it["drug_id"])
            qty = int(it.get("quantity") or 1)
            if drug.stock < qty:
                raise AppError("OUT_OF_STOCK", f"insufficient stock for {drug.name}", 409)
            drug.stock -= qty
            lines.append({"drug_id": drug.id, "drug_name": drug.name, "quantity": qty, "unit_price": drug.price,
                          "amount": qty * drug.price})
            if drug.stock <= drug.reorder_level and not drug.below_reorder:
                drug.below_reorder = 1
                publish(s, Outbox, "StockBelowReorderLevel", {"drug_id": drug.id, "level": drug.stock,
                                                              "reorder_level": drug.reorder_level, "category": drug.category})
                telemetry.counter("sh.pharmacy.stock_low", category=drug.category)
                log("stock.below_reorder", "WARNING", drug_id=drug.id, stock_level=drug.stock)
        d = Dispense(id="DS-" + uuid.uuid4().hex[:6].upper(), prescription_id=q.id, items=lines, dispensed_by=c.user_id)
        s.add(d)
        q.status = "dispensed"
        audit(s, Audit, c, "write.dispense", "dispenses", patient_id=q.patient_id)
        publish(s, Outbox, "MedicationDispensed", {"prescription_id": q.id, "dispense_id": d.id, "patient_id": q.patient_id,
                                                   "encounter_id": q.encounter_id, "items": lines}, patient_id=q.patient_id)
        return {"id": d.id, "items": lines}


@app.get("/v1/stock", tags=["v1"])
def stock(c: Caller = Depends(require_role("pharmacist", "administrator", "service", "doctor"))):
    with db.session() as s:
        return [{"id": d.id, "name": d.name, "category": d.category, "stock": d.stock, "reorder_level": d.reorder_level,
                 "below_reorder": d.stock <= d.reorder_level} for d in s.query(Drug).order_by(Drug.name)]


@app.get("/v1/stock/alerts", tags=["v1"])
def stock_alerts(c: Caller = Depends(require_role("pharmacist", "administrator", "service"))):
    with db.session() as s:
        rows = s.query(Drug).filter(Drug.stock <= Drug.reorder_level).all()
        return {"items": [{"id": d.id, "name": d.name, "stock": d.stock, "reorder_level": d.reorder_level,
                           "category": d.category} for d in rows], "query": "pharmacy-service GET /v1/stock/alerts"}


class RestockIn(BaseModel):
    quantity: int = Field(gt=0, le=10000)


@app.post("/v1/stock/{drug_id}/restock", tags=["v1"])
def restock(drug_id: str, body: RestockIn, c: Caller = Depends(require_role("pharmacist", "administrator"))):
    with db.session() as s:
        d = s.get(Drug, drug_id)
        if not d:
            raise NotFound("drug")
        d.stock += body.quantity
        if d.stock > d.reorder_level:
            d.below_reorder = 0
        audit(s, Audit, c, "write.stock", "drugs")
        return {"id": d.id, "stock": d.stock}


_ = Text
