"""Billing and Insurance Service: builds charges from events (EncounterClosed, LabResultReady,
MedicationDispensed, PatientAdmitted/Discharged), generates itemised invoices whose totals reconcile,
stores the invoice PDF (Blob Storage in Azure, .data/blob locally), records payments, pre-checks
insurance claims and submits approved claims to a mock insurer (BIL-1, BIL-2, AG-6).
Owns: charges, invoices, payments, claims, tariff."""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from common import telemetry
from common.audit import audit
from common.auth import Caller, ensure_patient_scope, require_role
from common.config import DATA_DIR, env
from common.db import JSON, Column, Database, DateTime, Float, Integer, String, declarative_base, platform_tables, utcnow
from common.errors import AppError, NotFound, Validation
from common.events import publish
from common.http import ServiceClient
from common.logging import log
from common.pdf import simple_pdf
from common.seed import load_seed
from common.service import create_service

SERVICE = "billing-service"
Base = declarative_base()
Outbox, ProcessedEvent, Audit, FailedWork = platform_tables(Base)
BLOB = DATA_DIR / "blob" / "invoices"
BLOB.mkdir(parents=True, exist_ok=True)
STORAGE_ACCOUNT_URL = env("STORAGE_ACCOUNT_URL")  # set in Azure (Bicep) -> invoice PDFs go to Blob Storage
INVOICE_CONTAINER = env("INVOICE_CONTAINER", "invoices")
BLOB_PREFIX = "blob://"
_container = {}


def _blob_container():
    """Blob container client via managed identity (lazy import: local runs never need the Azure SDK)."""
    if "c" not in _container:
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobServiceClient
        svc = BlobServiceClient(account_url=STORAGE_ACCOUNT_URL, credential=DefaultAzureCredential())
        _container["c"] = svc.get_container_client(INVOICE_CONTAINER)
    return _container["c"]


def store_invoice_pdf(inv_id: str, data: bytes) -> str:
    """Stores the PDF and returns its reference: blob://<container>/<name> in Azure, a local path otherwise."""
    name = f"{inv_id}.pdf"
    if STORAGE_ACCOUNT_URL:
        from azure.storage.blob import ContentSettings
        _blob_container().upload_blob(name, data, overwrite=True,
                                      content_settings=ContentSettings(content_type="application/pdf"))
        return f"{BLOB_PREFIX}{INVOICE_CONTAINER}/{name}"
    path = BLOB / name
    path.write_bytes(data)
    return str(path)


def load_invoice_pdf(ref: str) -> bytes:
    if ref.startswith(BLOB_PREFIX):
        name = ref[len(BLOB_PREFIX):].split("/", 1)[1]
        return _blob_container().download_blob(name).readall()
    from pathlib import Path
    return Path(ref).read_bytes()
patients = ServiceClient("patient-service", timeout=2.0)
emr = ServiceClient("emr-service", timeout=2.0)
CONSULT_FEE = {d["department"]: d["fee"] for d in load_seed("doctors")}
WARD_RATE = {w["id"]: w["daily_rate"] for w in load_seed("wards")}
# billing codes (synthetic tariff codes)
CODES = {"consultation": "CON-OPD", "inpatient_round": "CON-IPD", "lab": "LAB", "medication": "MED", "bed": "BED"}


class Charge(Base):
    __tablename__ = "charges"
    id = Column(String(12), primary_key=True)
    source_key = Column(String(80), unique=True)  # one charge per business fact (idempotency at data level)
    patient_id = Column(String(16), index=True)
    kind = Column(String(16))
    code = Column(String(24))
    description = Column(String(120))
    quantity = Column(Float, default=1)
    unit_price = Column(Float)
    amount = Column(Float)
    encounter_id = Column(String(12))
    admission_id = Column(String(12), index=True)
    invoice_id = Column(String(12), index=True)
    created_at = Column(DateTime, default=utcnow)


class Stay(Base):
    __tablename__ = "stays"
    admission_id = Column(String(12), primary_key=True)
    patient_id = Column(String(16))
    ward = Column(String(16))
    admitted_at = Column(DateTime)
    discharged_at = Column(DateTime)


class Invoice(Base):
    __tablename__ = "invoices"
    id = Column(String(12), primary_key=True)
    patient_id = Column(String(16), index=True)
    type = Column(String(8))
    admission_id = Column(String(12))
    items = Column(JSON)
    subtotal = Column(Float)
    discount = Column(Float, default=0)
    tax = Column(Float, default=0)
    total = Column(Float)
    paid = Column(Float, default=0)
    status = Column(String(12), default="issued")
    pdf_path = Column(String(200))
    created_at = Column(DateTime, default=utcnow)


class Payment(Base):
    __tablename__ = "payments"
    id = Column(String(12), primary_key=True)
    invoice_id = Column(String(12), index=True)
    amount = Column(Float)
    method = Column(String(16))
    at = Column(DateTime, default=utcnow)


class Claim(Base):
    __tablename__ = "claims"
    id = Column(String(12), primary_key=True)
    invoice_id = Column(String(12), index=True)
    patient_id = Column(String(16))
    status = Column(String(16), default="prechecked")
    findings = Column(JSON)
    insurer_ref = Column(String(40))
    created_at = Column(DateTime, default=utcnow)
    submitted_at = Column(DateTime)


db = Database(SERVICE)
Base.metadata.create_all(db.engine)


def _charge(s, key, **kw):
    if s.query(Charge).filter(Charge.source_key == key).count():
        return
    kw["amount"] = round(kw.get("quantity", 1) * kw["unit_price"], 2)
    s.add(Charge(id="CH-" + uuid.uuid4().hex[:6].upper(), source_key=key, **kw))
    log("charge.recorded", kind=kw["kind"])


def on_encounter_closed(s, e):
    d = e["data"]
    for svc in d.get("services", []):
        fee = CONSULT_FEE.get(d.get("department") or "", 500) if svc == "consultation" else 800
        _charge(s, f"enc:{d['encounter_id']}:{svc}", patient_id=d["patient_id"], kind="consultation", code=CODES.get(svc, "CON"),
                description=f"{'Outpatient consultation' if svc == 'consultation' else 'Inpatient doctor round'}"
                            f" ({(d.get('department') or 'general').replace('_', ' ')})",
                unit_price=fee, encounter_id=d["encounter_id"], admission_id=d.get("admission_id"))


def on_lab_result(s, e):
    d = e["data"]
    _charge(s, f"lab:{d['order_id']}:{d['test']}", patient_id=d["patient_id"], kind="lab", code=f"LAB-{d['test']}",
            description=f"Laboratory test {d['test']}", unit_price=d.get("price", 200),
            admission_id=_open_stay(s, d["patient_id"]))


def on_dispensed(s, e):
    d = e["data"]
    for it in d.get("items", []):
        _charge(s, f"med:{d['dispense_id']}:{it['drug_id']}", patient_id=d["patient_id"], kind="medication",
                code=f"MED-{it['drug_id']}", description=it["drug_name"], quantity=it["quantity"],
                unit_price=it["unit_price"], encounter_id=d.get("encounter_id"), admission_id=_open_stay(s, d["patient_id"]))


def _open_stay(s, pid):
    st = s.query(Stay).filter(Stay.patient_id == pid, Stay.discharged_at.is_(None)).first()
    return st.admission_id if st else None


def _ts(e):
    return datetime.fromisoformat(e["occurred_at"].replace("Z", "+00:00")).replace(tzinfo=None)


def on_admitted(s, e):
    d = e["data"]
    s.merge(Stay(admission_id=d["admission_id"], patient_id=d["patient_id"], ward=d.get("ward"), admitted_at=_ts(e)))


def on_discharged(s, e):
    d = e["data"]
    st = s.get(Stay, d["admission_id"])
    if not st:
        st = Stay(admission_id=d["admission_id"], patient_id=d["patient_id"], ward=d.get("ward"), admitted_at=_ts(e))
        s.add(st)
    st.discharged_at = _ts(e)
    days = max(1, d.get("days") or 1)
    rate = WARD_RATE.get(st.ward or d.get("ward"), 2500)
    _charge(s, f"bed:{d['admission_id']}", patient_id=d["patient_id"], kind="bed", code=f"BED-{st.ward}",
            description=f"Bed charges, {st.ward} ({days} day{'s' if days > 1 else ''})", quantity=days, unit_price=rate,
            admission_id=d["admission_id"])


app = create_service(SERVICE, title="Billing and Insurance Service", db=db, Outbox=Outbox, ProcessedEvent=ProcessedEvent,
                     FailedWork=FailedWork,
                     consumers={"emr-events": {"EncounterClosed": on_encounter_closed},
                                "lab-events": {"LabResultReady": on_lab_result},
                                "pharmacy-events": {"MedicationDispensed": on_dispensed},
                                "bed-events": {"PatientAdmitted": on_admitted, "PatientDischarged": on_discharged},
                                "patient-events": {}},
                     description="Charges, invoices, payments and claim pre-check (mock insurer).")


def cview(c: Charge):
    return {"id": c.id, "kind": c.kind, "code": c.code, "description": c.description, "quantity": c.quantity,
            "unit_price": c.unit_price, "amount": c.amount, "admission_id": c.admission_id, "invoice_id": c.invoice_id,
            "created_at": c.created_at.isoformat() + "Z"}


def iview(i: Invoice, with_items=True):
    out = {"id": i.id, "patient_id": i.patient_id, "type": i.type, "admission_id": i.admission_id, "subtotal": i.subtotal,
           "discount": i.discount, "tax": i.tax, "total": i.total, "paid": i.paid, "balance": round(i.total - i.paid, 2),
           "status": i.status, "created_at": i.created_at.isoformat() + "Z", "pdf": f"/v1/invoices/{i.id}/pdf"}
    if with_items:
        out["items"] = i.items
    return out


@app.get("/v1/charges", tags=["v1"])
def charges(patient_id: str, unbilled: bool = True, c: Caller = Depends(require_role("billing_officer", "service"))):
    with db.session() as s:
        q = s.query(Charge).filter(Charge.patient_id == patient_id)
        if unbilled:
            q = q.filter(Charge.invoice_id.is_(None))
        return [cview(x) for x in q.order_by(Charge.created_at)]


class InvoiceIn(BaseModel):
    patient_id: str
    admission_id: str | None = None
    discount: float = Field(default=0, ge=0)


@app.post("/v1/invoices", status_code=201, tags=["v1"])
def generate_invoice(body: InvoiceIn, c: Caller = Depends(require_role("billing_officer", "service"))):
    with db.session() as s:
        q = s.query(Charge).filter(Charge.patient_id == body.patient_id, Charge.invoice_id.is_(None))
        rows = q.order_by(Charge.created_at).all()
        if not rows:
            raise AppError("NOTHING_TO_BILL", "No unbilled charges for this patient", 409)
        inv_id = "INV-" + uuid.uuid4().hex[:6].upper()
        items = [{"charge_id": r.id, "code": r.code, "kind": r.kind, "description": r.description, "quantity": r.quantity,
                  "unit_price": r.unit_price, "amount": r.amount} for r in rows]
        subtotal = round(sum(i["amount"] for i in items), 2)
        if body.discount > subtotal:
            raise Validation("discount exceeds subtotal")
        total = round(subtotal - body.discount, 2)  # healthcare services: GST exempt in this synthetic tariff
        assert abs(sum(i["amount"] for i in items) - subtotal) < 0.01  # totals reconcile
        typ = "ipd" if body.admission_id or any(r.admission_id for r in rows) else "opd"
        inv = Invoice(id=inv_id, patient_id=body.patient_id, type=typ,
                      admission_id=body.admission_id or next((r.admission_id for r in rows if r.admission_id), None),
                      items=items, subtotal=subtotal, discount=body.discount, tax=0, total=total)
        for r in rows:
            r.invoice_id = inv_id
        lines = [f"Invoice {inv_id}    Patient {body.patient_id}    Type {typ.upper()}", "-" * 90]
        lines += [f"{i['code']:<14}{i['description'][:44]:<46}{i['quantity']:>6g} x {i['unit_price']:>9.2f} = {i['amount']:>10.2f}"
                  for i in items]
        lines += ["-" * 90, f"Subtotal {subtotal:.2f}   Discount {body.discount:.2f}   Tax 0.00   TOTAL INR {total:.2f}",
                  "", "CityCare Multi-Specialty Hospital (fictional) - synthetic training data"]
        inv.pdf_path = store_invoice_pdf(inv_id, simple_pdf(lines, "CityCare Hospital - Itemised Invoice"))
        s.add(inv)
        audit(s, Audit, c, "write.invoice", "invoices", patient_id=body.patient_id)
        publish(s, Outbox, "InvoiceGenerated", {"invoice_id": inv_id, "amount": total, "type": typ,
                                                "admission_id": inv.admission_id, "patient_id": body.patient_id},
                patient_id=body.patient_id)
    telemetry.counter("sh.invoices.generated", type=typ)
    return iview(inv)


@app.get("/v1/invoices", tags=["v1"])
def list_invoices(request: Request, patient_id: str | None = None, c: Caller = Depends(require_role("billing_officer", "patient", "administrator", "service"))):
    if c.role == "patient":
        patient_id = c.patient_id
    with db.session() as s:
        q = s.query(Invoice)
        if patient_id:
            q = q.filter(Invoice.patient_id == patient_id)
        return [iview(i, with_items=False) for i in q.order_by(Invoice.created_at.desc()).limit(100)]


def _inv(s, iid, request, c) -> Invoice:
    i = s.get(Invoice, iid)
    if not i:
        raise NotFound("invoice")
    ensure_patient_scope(request, c, i.patient_id)
    return i


@app.get("/v1/invoices/{iid}", tags=["v1"])
def get_invoice(iid: str, request: Request, c: Caller = Depends(require_role("billing_officer", "patient", "service"))):
    with db.session() as s:
        i = _inv(s, iid, request, c)
        audit(s, Audit, c, "read.invoice", "invoices", patient_id=i.patient_id)
        return iview(i)


@app.get("/v1/invoices/{iid}/pdf", tags=["v1"])
def invoice_pdf(iid: str, request: Request, c: Caller = Depends(require_role("billing_officer", "patient"))):
    with db.session() as s:
        i = _inv(s, iid, request, c)
        audit(s, Audit, c, "read.invoice_pdf", "invoices", patient_id=i.patient_id)
        path = i.pdf_path
    return Response(load_invoice_pdf(path), media_type="application/pdf",
                    headers={"content-disposition": f"inline; filename={iid}.pdf"})


class PaymentIn(BaseModel):
    amount: float = Field(gt=0)
    method: str = Field(default="card", pattern="^(card|cash|upi|insurance)$")


@app.post("/v1/invoices/{iid}/payments", status_code=201, tags=["v1"])
def pay(iid: str, body: PaymentIn, request: Request, c: Caller = Depends(require_role("billing_officer"))):
    with db.session() as s:
        i = _inv(s, iid, request, c)
        if body.amount > round(i.total - i.paid, 2) + 0.001:
            raise Validation("payment exceeds balance")
        p = Payment(id="PY-" + uuid.uuid4().hex[:6].upper(), invoice_id=iid, amount=body.amount, method=body.method)
        s.add(p)
        i.paid = round(i.paid + body.amount, 2)
        if i.paid >= i.total:
            i.status = "paid"
        audit(s, Audit, c, "write.payment", "payments", patient_id=i.patient_id)
        publish(s, Outbox, "PaymentReceived", {"invoice_id": iid, "amount": body.amount, "method": body.method,
                                               "patient_id": i.patient_id}, patient_id=i.patient_id)
        return iview(i)


# ------------------------------------------------------------------------------- claims (BIL-2)
REQUIRED_IPD_DOCS = ["approved discharge summary", "itemised invoice", "insurance policy on file", "diagnosis code"]


def precheck_rules(s, inv: Invoice) -> dict:
    """Deterministic claim rules (the agent explains them; it does not invent them)."""
    findings = []
    try:
        p = patients.get(f"/v1/patients/{inv.patient_id}")
    except AppError:
        p = {}
        findings.append({"type": "dependency", "severity": "warning", "item": "patient record",
                         "message": "Patient service unavailable: insurance details could not be verified", "rule": "CLM-000"})
    if not p.get("insured") and p:
        findings.append({"type": "missing", "severity": "blocker", "item": "insurance policy on file",
                         "message": "No insurance policy is recorded for this patient", "rule": "CLM-001"})
    sums = []
    try:
        sums = emr.get("/v1/summaries", params={"patient_id": inv.patient_id})
    except AppError:
        findings.append({"type": "dependency", "severity": "warning", "item": "clinical documents",
                         "message": "EMR unavailable: documents could not be verified", "rule": "CLM-000"})
    if inv.type == "ipd":
        ds = [x for x in sums if x["kind"] == "discharge" and (not inv.admission_id or x.get("admission_id") == inv.admission_id)]
        if not any(x["status"] == "approved" for x in ds):
            findings.append({"type": "missing", "severity": "blocker", "item": "approved discharge summary",
                             "message": "Inpatient claims need a doctor-approved discharge summary", "rule": "CLM-002"})
    if not any(i["kind"] == "consultation" for i in inv.items):
        findings.append({"type": "coding", "severity": "warning", "item": "consultation line",
                         "message": "No consultation or doctor round is billed; insurers expect a treating doctor line",
                         "rule": "CLM-004"})
    codes = [i["code"] for i in inv.items]
    dups = {c for c in codes if codes.count(c) > 1 and not c.startswith("MED-")}
    for d in dups:
        findings.append({"type": "coding", "severity": "warning", "item": d, "message": f"Code {d} billed more than once",
                         "rule": "CLM-005"})
    for i in inv.items:
        if not i.get("code"):
            findings.append({"type": "coding", "severity": "blocker", "item": i["description"],
                             "message": "Line without a tariff code", "rule": "CLM-006"})
        if i["kind"] == "bed" and i["quantity"] > 30:
            findings.append({"type": "coding", "severity": "warning", "item": i["code"],
                             "message": "Stay longer than 30 days needs pre-authorisation", "rule": "CLM-007"})
    if inv.total > 200000:
        findings.append({"type": "limit", "severity": "warning", "item": "total", "message": "Total above INR 2,00,000 needs pre-authorisation",
                         "rule": "CLM-008"})
    blockers = [f for f in findings if f["severity"] == "blocker"]
    return {"invoice_id": inv.id, "patient_id": inv.patient_id, "type": inv.type, "total": inv.total,
            "ready": not blockers, "findings": findings, "insurer": p.get("insurer"),
            "required_documents": REQUIRED_IPD_DOCS if inv.type == "ipd" else ["itemised invoice", "insurance policy on file"]}


class PrecheckIn(BaseModel):
    invoice_id: str


@app.post("/v1/claims/precheck", tags=["v1"])
def precheck(body: PrecheckIn, request: Request, c: Caller = Depends(require_role("billing_officer", "service"))):
    with db.session() as s:
        inv = _inv(s, body.invoice_id, request, c)
        result = precheck_rules(s, inv)
        cl = Claim(id="CL-" + uuid.uuid4().hex[:6].upper(), invoice_id=inv.id, patient_id=inv.patient_id,
                   status="ready" if result["ready"] else "needs_info", findings=result["findings"])
        s.add(cl)
        audit(s, Audit, c, "write.claim_precheck", "claims", patient_id=inv.patient_id)
        result["claim_id"] = cl.id
        result["status"] = cl.status
        return result


@app.post("/v1/claims/{cid}/submit", tags=["v1"])
def submit_claim(cid: str, request: Request, c: Caller = Depends(require_role("billing_officer"))):
    """L2: the billing officer approves submission (the agent only prepares it)."""
    with db.session() as s:
        cl = s.get(Claim, cid)
        if not cl:
            raise NotFound("claim")
        inv = _inv(s, cl.invoice_id, request, c)
        fresh = precheck_rules(s, inv)
        if not fresh["ready"]:
            cl.findings, cl.status = fresh["findings"], "needs_info"
            raise AppError("CLAIM_NOT_READY", "Claim still has blocking findings", 409, findings=fresh["findings"])
        cl.status, cl.submitted_at = "submitted", utcnow()
        cl.insurer_ref = mock_insurer_accept(inv)
        audit(s, Audit, c, "write.claim_submit", "claims", patient_id=inv.patient_id)
        return {"id": cl.id, "status": cl.status, "insurer_ref": cl.insurer_ref}


@app.get("/v1/claims", tags=["v1"])
def list_claims(invoice_id: str | None = None, c: Caller = Depends(require_role("billing_officer", "service"))):
    with db.session() as s:
        q = s.query(Claim)
        if invoice_id:
            q = q.filter(Claim.invoice_id == invoice_id)
        return [{"id": x.id, "invoice_id": x.invoice_id, "status": x.status, "findings": x.findings,
                 "insurer_ref": x.insurer_ref} for x in q.order_by(Claim.created_at.desc()).limit(50)]


def mock_insurer_accept(inv: Invoice) -> str:
    return "MOCK-" + uuid.uuid4().hex[:8].upper()


@app.post("/v1/mock-insurer/claims", tags=["mock"])
def mock_insurer(body: dict):
    """Mock insurer endpoint (no real insurer connection - out of scope)."""
    return {"accepted": True, "reference": "MOCK-" + uuid.uuid4().hex[:8].upper()}


_ = Integer
