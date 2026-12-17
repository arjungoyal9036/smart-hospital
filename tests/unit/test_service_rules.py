"""Service business-rule unit tests (spec 10.1, Phase 6.5).

Pure rules are tested directly; rules that live in endpoints run in-process through FastAPI's TestClient
against each service's own SQLite file in the isolated test data directory (tests/conftest.py sets
SH_DATA_DIR). Startup hooks (outbox relay, consumers, background sweepers) are NOT started - no network,
no broker. Every test uses fresh ids so tests are independent and deterministic."""
from __future__ import annotations

import sys
import types
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from common.auth import issue_token
from common.seed import load_seed


def _hdr(role: str, **kw) -> dict:
    return {"authorization": "Bearer " + issue_token(f"test-{role}", role, **kw)}


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"


def _outbox(mod, event_type: str) -> list[dict]:
    with mod.db.session() as s:
        return [r.payload for r in s.query(mod.Outbox).filter(mod.Outbox.event_type == event_type)]


# --------------------------------------------------------------------------------------------- lab
@pytest.fixture(scope="module")
def lab():
    from services.lab.app import main
    return main


def _testdef(lab, code):
    t = next(x for x in load_seed("lab_tests") if x["code"] == code)
    return lab.TestDef(**t)


@pytest.mark.parametrize("code,value,flag", [
    ("K", 4.2, "normal"), ("K", 3.5, "normal"), ("K", 5.1, "normal"),       # range bounds are inclusive
    ("K", 3.4, "low"), ("K", 5.2, "high"),
    ("K", 2.8, "critical_low"), ("K", 2.1, "critical_low"),                # critical threshold is inclusive
    ("K", 6.2, "critical_high"), ("K", 6.9, "critical_high"),
    ("HB", 6.9, "critical_low"), ("HB", 11.9, "low"), ("WBC", 13.2, "high"), ("WBC", 30.0, "critical_high"),
])
def test_lab_reference_range_flagging(lab, code, value, flag):
    assert lab.flag_value(_testdef(lab, code), value) == flag


def test_lab_flagging_with_open_ended_range(lab):
    t = lab.TestDef(code="X", ref_low=None, ref_high=10.0, crit_low=None, crit_high=None)
    assert lab.flag_value(t, -100) == "normal" and lab.flag_value(t, 10.5) == "high"


def test_lab_critical_value_raises_alert_and_event(lab):
    client = TestClient(lab.app)
    oid = _uid("O")
    with lab.db.session() as s:
        s.add(lab.Order(id=oid, patient_id="P-9001", doctor_id="D-01", tests=["K", "HB"]))
    r = client.post(f"/v1/lab/orders/{oid}/results", headers=_hdr("lab_technician"),
                    json={"results": [{"test": "K", "value": 6.9}, {"test": "HB", "value": 13.5}]})
    assert r.status_code == 201, r.text
    flags = {x["test"]: x["flag"] for x in r.json()["results"]}
    assert flags == {"K": "critical_high", "HB": "normal"}
    with lab.db.session() as s:
        alerts = s.query(lab.CriticalAlert).filter(lab.CriticalAlert.order_id == oid).all()
        assert [a.test for a in alerts] == ["K"] and alerts[0].doctor_id == "D-01"
        assert s.get(lab.Order, oid).status == "resulted"
    crit = [e for e in _outbox(lab, "CriticalLabValueDetected") if e["data"]["order_id"] == oid]
    ready = [e for e in _outbox(lab, "LabResultReady") if e["data"]["order_id"] == oid]
    assert len(crit) == 1 and crit[0]["data"]["flag"] == "critical_high"
    assert {e["data"]["test"]: (e["data"]["abnormal"], e["data"]["critical"]) for e in ready} == \
        {"K": (True, True), "HB": (False, False)}


def test_lab_rejects_results_for_tests_not_ordered_and_tracks_partial(lab):
    client = TestClient(lab.app)
    oid = _uid("O")
    with lab.db.session() as s:
        s.add(lab.Order(id=oid, patient_id="P-9002", doctor_id="D-01", tests=["WBC", "HB"]))
    r = client.post(f"/v1/lab/orders/{oid}/results", headers=_hdr("lab_technician"),
                    json={"results": [{"test": "K", "value": 4.0}]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    r = client.post(f"/v1/lab/orders/{oid}/results", headers=_hdr("lab_technician"),
                    json={"results": [{"test": "WBC", "value": 5.0}]})
    assert r.status_code == 201
    with lab.db.session() as s:
        assert s.get(lab.Order, oid).status == "partial"
        assert not s.query(lab.CriticalAlert).filter(lab.CriticalAlert.order_id == oid).count()


def test_lab_worklist_read_is_audited(lab):
    client = TestClient(lab.app)
    with lab.db.session() as s:
        before = s.query(lab.Audit).filter(lab.Audit.action == "read.lab_orders").count()
    assert client.get("/v1/lab/orders", headers=_hdr("lab_technician")).status_code == 200
    with lab.db.session() as s:
        rows = s.query(lab.Audit).filter(lab.Audit.action == "read.lab_orders").all()
        assert len(rows) == before + 1 and rows[-1].purpose.startswith("worklist:")


# ---------------------------------------------------------------------------------------- pharmacy
@pytest.fixture(scope="module")
def pharmacy():
    from services.pharmacy.app import main
    return main


def _approved_rx(ph, drug_id, qty, stock, reorder):
    rx = _uid("RX")
    with ph.db.session() as s:
        d = s.get(ph.Drug, drug_id)
        d.stock, d.reorder_level, d.below_reorder = stock, reorder, 0
        s.add(ph.QueueItem(id=rx, patient_id="P-9003", encounter_id="E-1", status="approved",
                           items=[{"drug_id": drug_id, "quantity": qty, "dose_mg": 500, "frequency_per_day": 1, "days": 1}]))
    return rx


def test_pharmacy_dispense_crossing_reorder_level_raises_one_low_stock_event(pharmacy):
    client = TestClient(pharmacy.app)
    before = len([e for e in _outbox(pharmacy, "StockBelowReorderLevel") if e["data"]["drug_id"] == "DR-001"])
    rx1 = _approved_rx(pharmacy, "DR-001", qty=5, stock=103, reorder=100)
    r = client.post("/v1/dispense", headers=_hdr("pharmacist"), json={"prescription_id": rx1})
    assert r.status_code == 201, r.text
    assert r.json()["items"][0]["amount"] == 5 * r.json()["items"][0]["unit_price"]
    with pharmacy.db.session() as s:
        d = s.get(pharmacy.Drug, "DR-001")
        assert d.stock == 98 and d.below_reorder == 1
    # a second dispense while still below the level does not raise the event again
    rx2 = _approved_rx(pharmacy, "DR-001", qty=1, stock=98, reorder=100)
    with pharmacy.db.session() as s:
        s.get(pharmacy.Drug, "DR-001").below_reorder = 1
    assert client.post("/v1/dispense", headers=_hdr("pharmacist"), json={"prescription_id": rx2}).status_code == 201
    after = [e for e in _outbox(pharmacy, "StockBelowReorderLevel") if e["data"]["drug_id"] == "DR-001"]
    assert len(after) == before + 1 and after[-1]["data"]["level"] == 98
    alerts = client.get("/v1/stock/alerts", headers=_hdr("pharmacist")).json()["items"]
    assert any(a["id"] == "DR-001" for a in alerts)


def test_pharmacy_restock_above_level_clears_low_stock_flag(pharmacy):
    client = TestClient(pharmacy.app)
    _approved_rx(pharmacy, "DR-002", qty=1, stock=10, reorder=40)
    with pharmacy.db.session() as s:
        s.get(pharmacy.Drug, "DR-002").below_reorder = 1
    r = client.post("/v1/stock/DR-002/restock", headers=_hdr("pharmacist"), json={"quantity": 20})
    with pharmacy.db.session() as s:
        assert r.json()["stock"] == 30 and s.get(pharmacy.Drug, "DR-002").below_reorder == 1  # still at/below 40
    client.post("/v1/stock/DR-002/restock", headers=_hdr("pharmacist"), json={"quantity": 100})
    with pharmacy.db.session() as s:
        assert s.get(pharmacy.Drug, "DR-002").below_reorder == 0


def test_pharmacy_out_of_stock_and_unverified_prescriptions_are_refused(pharmacy):
    client = TestClient(pharmacy.app)
    rx = _approved_rx(pharmacy, "DR-001", qty=50, stock=10, reorder=5)
    r = client.post("/v1/dispense", headers=_hdr("pharmacist"), json={"prescription_id": rx})
    assert r.status_code == 409 and r.json()["error"]["code"] == "OUT_OF_STOCK"
    with pharmacy.db.session() as s:
        assert s.get(pharmacy.Drug, "DR-001").stock == 10  # nothing taken on failure
        s.get(pharmacy.QueueItem, rx).status = "pending_review"
    r = client.post("/v1/dispense", headers=_hdr("pharmacist"), json={"prescription_id": rx})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"


# ------------------------------------------------------------------------------------- appointment
@pytest.fixture(scope="module")
def appointment():
    from services.appointment.app import main
    return main


def _fake_slot(monkeypatch, appt, start: str):
    def slot(slot_id):
        doctor_id = slot_id.split("|")[0]
        return {"slot_id": slot_id, "doctor_id": doctor_id, "department": "ent", "start": start,
                "doctor_name": "Dr Test", "fee": 500}
    monkeypatch.setattr(appt, "_slot_from_doctor", slot)


def test_appointment_slot_can_be_booked_only_once(appointment, monkeypatch):
    start = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M")
    slot_id = f"D-{uuid.uuid4().hex[:4]}|{start}"
    _fake_slot(monkeypatch, appointment, start)
    client = TestClient(appointment.app)
    first = client.post("/v1/appointments", headers=_hdr("receptionist"),
                        json={"patient_id": "P-9101", "slot_id": slot_id, "channel": "reception"})
    assert first.status_code == 201, first.text
    second = client.post("/v1/appointments", headers=_hdr("receptionist"),
                         json={"patient_id": "P-9102", "slot_id": slot_id, "channel": "reception"})
    assert second.status_code == 409 and second.json()["error"]["code"] == "DB_CONFLICT"
    with appointment.db.session() as s:
        assert s.query(appointment.Appointment).filter(appointment.Appointment.slot_id == slot_id).count() == 1
        assert s.get(appointment.SlotLock, slot_id).appointment_id == first.json()["id"]


def test_appointment_in_the_past_is_rejected(appointment, monkeypatch):
    start = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    _fake_slot(monkeypatch, appointment, start)
    r = TestClient(appointment.app).post("/v1/appointments", headers=_hdr("receptionist"),
                                         json={"patient_id": "P-9103", "slot_id": f"D-01|{start}", "channel": "reception"})
    assert r.status_code == 422


def test_appointment_slot_lock_is_unique_at_database_level(appointment):
    sid = f"D-99|{uuid.uuid4().hex[:8]}"
    with appointment.db.session() as s:
        s.add(appointment.SlotLock(slot_id=sid, appointment_id="A-1"))
    with pytest.raises(IntegrityError):
        with appointment.db.session() as s:
            s.add(appointment.SlotLock(slot_id=sid, appointment_id="A-2"))


# ------------------------------------------------------------------------------------------ billing
@pytest.fixture(scope="module")
def billing():
    from services.billing.app import main
    return main


def _env(data, pid):
    return {"event_id": uuid.uuid4().hex, "occurred_at": "2026-12-17T09:00:00Z", "data": {**data, "patient_id": pid}}


def _charges_for(billing, pid):
    with billing.db.session() as s:
        billing.on_encounter_closed(s, _env({"encounter_id": _uid("E"), "services": ["consultation"],
                                             "department": "ent"}, pid))
        billing.on_lab_result(s, _env({"order_id": _uid("O"), "test": "K", "price": 220}, pid))
        disp = _env({"dispense_id": _uid("DS"), "items": [{"drug_id": "DR-001", "drug_name": "Amoxicillin 500 mg",
                                                           "quantity": 15, "unit_price": 12.5}]}, pid)
        billing.on_dispensed(s, disp)
        billing.on_dispensed(s, disp)  # duplicate business fact -> still one charge


def test_billing_charges_are_idempotent_per_business_fact(billing):
    pid = _uid("P")
    _charges_for(billing, pid)
    with billing.db.session() as s:
        rows = s.query(billing.Charge).filter(billing.Charge.patient_id == pid).all()
    assert sorted(r.kind for r in rows) == ["consultation", "lab", "medication"]
    med = next(r for r in rows if r.kind == "medication")
    assert med.amount == round(15 * 12.5, 2)


def test_billing_invoice_totals_reconcile(billing):
    pid = _uid("P")
    _charges_for(billing, pid)
    client = TestClient(billing.app)
    r = client.post("/v1/invoices", headers=_hdr("billing_officer"), json={"patient_id": pid, "discount": 100})
    assert r.status_code == 201, r.text
    inv = r.json()
    amounts = [i["amount"] for i in inv["items"]]
    assert all(abs(i["quantity"] * i["unit_price"] - i["amount"]) < 0.01 for i in inv["items"])
    assert inv["subtotal"] == round(sum(amounts), 2)
    assert inv["total"] == round(inv["subtotal"] - 100 + inv["tax"], 2) and inv["balance"] == inv["total"]
    assert inv["type"] == "opd" and len(inv["items"]) == 3
    # every charge is billed exactly once
    again = client.post("/v1/invoices", headers=_hdr("billing_officer"), json={"patient_id": pid})
    assert again.status_code == 409 and again.json()["error"]["code"] == "NOTHING_TO_BILL"
    # payments cannot exceed the balance; paying the balance settles the invoice
    over = client.post(f"/v1/invoices/{inv['id']}/payments", headers=_hdr("billing_officer"),
                       json={"amount": inv["total"] + 1, "method": "card"})
    assert over.status_code == 422
    paid = client.post(f"/v1/invoices/{inv['id']}/payments", headers=_hdr("billing_officer"),
                       json={"amount": inv["total"], "method": "upi"}).json()
    assert paid["status"] == "paid" and paid["balance"] == 0


def test_billing_discount_cannot_exceed_subtotal(billing):
    pid = _uid("P")
    _charges_for(billing, pid)
    r = TestClient(billing.app).post("/v1/invoices", headers=_hdr("billing_officer"),
                                     json={"patient_id": pid, "discount": 10_000_000})
    assert r.status_code == 422
    with billing.db.session() as s:  # nothing was billed by the failed attempt
        assert not s.query(billing.Charge).filter(billing.Charge.patient_id == pid, billing.Charge.invoice_id.isnot(None)).count()


def test_billing_invoice_pdf_stored_locally_and_downloadable(billing):
    pid = _uid("P")
    _charges_for(billing, pid)
    client = TestClient(billing.app)
    inv = client.post("/v1/invoices", headers=_hdr("billing_officer"), json={"patient_id": pid}).json()
    with billing.db.session() as s:
        ref = s.get(billing.Invoice, inv["id"]).pdf_path
    assert not ref.startswith(billing.BLOB_PREFIX) and ref.endswith(f"{inv['id']}.pdf")
    r = client.get(f"/v1/invoices/{inv['id']}/pdf", headers=_hdr("billing_officer"))
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")


def test_billing_invoice_pdf_goes_to_blob_storage_when_configured(billing, monkeypatch):
    store: dict[str, bytes] = {}

    class FakeContainer:
        def upload_blob(self, name, data, overwrite=False, content_settings=None):
            assert overwrite and content_settings.content_type == "application/pdf"
            store[name] = data

        def download_blob(self, name):
            return types.SimpleNamespace(readall=lambda: store[name])

    fake_blob = types.ModuleType("azure.storage.blob")
    fake_blob.ContentSettings = lambda content_type: types.SimpleNamespace(content_type=content_type)
    monkeypatch.setitem(sys.modules, "azure.storage.blob", fake_blob)
    monkeypatch.setattr(billing, "STORAGE_ACCOUNT_URL", "https://example.blob.core.windows.net")
    monkeypatch.setattr(billing, "_blob_container", lambda: FakeContainer())
    ref = billing.store_invoice_pdf("INV-TEST01", b"%PDF-1.4 test")
    assert ref == f"blob://{billing.INVOICE_CONTAINER}/INV-TEST01.pdf" and store == {"INV-TEST01.pdf": b"%PDF-1.4 test"}
    assert billing.load_invoice_pdf(ref) == b"%PDF-1.4 test"
    assert not (billing.BLOB / "INV-TEST01.pdf").exists()


# ----------------------------------------------------------------------------------------- bed/ward
@pytest.fixture(scope="module")
def bedward():
    from services.bed_ward.app import main
    return main


def _free_bed(bw, exclude=()):
    with bw.db.session() as s:
        return next(b.id for b in s.query(bw.Bed).filter(bw.Bed.status == "free").order_by(bw.Bed.id) if b.id not in exclude)


def test_bed_holds_one_patient_at_a_time(bedward):
    client = TestClient(bedward.app)
    bed = _free_bed(bedward)
    a = client.post("/v1/admissions", headers=_hdr("nurse"), json={"patient_id": _uid("P"), "bed_id": bed})
    assert a.status_code == 201, a.text
    b = client.post("/v1/admissions", headers=_hdr("nurse"), json={"patient_id": _uid("P"), "bed_id": bed})
    assert b.status_code == 409 and b.json()["error"]["code"] == "DB_CONFLICT"
    with bedward.db.session() as s:
        assert s.get(bedward.Bed, bed).current_admission == a.json()["id"]
    d = client.post(f"/v1/admissions/{a.json()['id']}/discharge", headers=_hdr("nurse"), json={"reason": "discharged"})
    assert d.status_code == 200 and d.json()["days"] >= 1
    with bedward.db.session() as s:  # freed for the next patient only after cleaning
        bd = s.get(bedward.Bed, bed)
        assert bd.current_admission is None and bd.status == "cleaning"


def test_patient_cannot_be_admitted_twice(bedward):
    client = TestClient(bedward.app)
    pid = _uid("P")
    bed1 = _free_bed(bedward)
    assert client.post("/v1/admissions", headers=_hdr("nurse"), json={"patient_id": pid, "bed_id": bed1}).status_code == 201
    bed2 = _free_bed(bedward, exclude={bed1})
    r = client.post("/v1/admissions", headers=_hdr("nurse"), json={"patient_id": pid, "bed_id": bed2})
    assert r.status_code == 409
    with bedward.db.session() as s:
        assert s.get(bedward.Bed, bed2).status == "free"


def test_bed_admission_reference_is_unique_at_database_level(bedward):
    bed1 = _free_bed(bedward)
    bed2 = _free_bed(bedward, exclude={bed1})
    adm = _uid("AD")
    with pytest.raises(IntegrityError):
        with bedward.db.session() as s:
            s.get(bedward.Bed, bed1).current_admission = adm
            s.get(bedward.Bed, bed2).current_admission = adm
    with bedward.db.session() as s:  # rolled back
        assert s.get(bedward.Bed, bed1).current_admission is None
