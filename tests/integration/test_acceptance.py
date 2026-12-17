"""Acceptance tests T3, T6, T7 (spec 10.2) against the running platform (marked `live`).
T1, T2, T5, T9 are in test_live.py; T4 is end-to-end scenario 3 (tests/e2e/scenarios.py); T8 is in the load
test (tests/load/load_test.py --kill); T10 is the CD pipeline (.github/workflows/deploy.yml + infra/scripts/smoke-test.sh)."""
from __future__ import annotations

import time
from datetime import date, timedelta

import httpx
import pytest

pytestmark = pytest.mark.live
CONTROL = "/control"


def wait(fn, timeout=30, every=0.7):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(every)
    return fn()


def free_slot(gw, dep="ent"):
    for ahead in range(5, 20):
        day = (date.today() + timedelta(days=ahead)).isoformat()
        s = gw("reception").get("/appointment/slots", params={"department": dep, "date": day}).json()
        if s:
            return s[len(s) // 2]["slot_id"]
    raise AssertionError("no free slot")


def test_t3_notification_sent_once_after_service_restart(gw):
    """Stop the Notification Service, book, restart: the confirmation is sent exactly once (outbox + idempotent consumer)."""
    sre = gw("sre")
    assert sre.post(f"{CONTROL}/stop/notification-service").status_code == 200
    try:
        r = gw("reception").post("/appointment/appointments", json={"patient_id": "P-1033", "slot_id": free_slot(gw), "channel": "reception"})
        assert r.status_code == 201, r.text  # booking does not depend on the notification service being up
        appt = r.json()["id"]
        time.sleep(3)
    finally:
        assert sre.post(f"{CONTROL}/start/notification-service").status_code == 200

    def confirmations():
        try:
            rows = gw("reception").get("/notification/notifications", params={"ref": appt}).json()
        except httpx.HTTPError:
            return None
        return [n for n in rows if n.get("template") == "appointment_confirmed"] if isinstance(rows, list) else None
    sent = wait(lambda: [n for n in (confirmations() or []) if n["status"] == "sent"], timeout=60)
    assert len(sent) == 1
    time.sleep(3)
    assert len(confirmations()) == 1  # no duplicate after redelivery


def test_t6_allergy_conflict_warning_with_source(gw):
    """Prescribe amoxicillin to a patient with a recorded penicillin allergy: the pharmacist sees an allergy warning with its source."""
    doc = gw("doctor")
    enc = doc.post("/emr/encounters", json={"patient_id": "P-1004", "complaint": "Sore throat", "department": "general_medicine"}).json()
    rx = doc.post("/emr/prescriptions", json={"encounter_id": enc["id"], "items": [{"drug_id": "DR-001", "dose_mg": 500, "frequency_per_day": 3, "days": 5}]})
    assert rx.status_code == 201, rx.text
    rid = rx.json()["id"]
    item = wait(lambda: next((q for q in gw("pharmacist").get("/pharmacy/queue").json() if q["id"] == rid and q.get("safety_review")), None))
    warnings = item["safety_review"]["warnings"]
    allergy = [w for w in warnings if w["type"] == "allergy"]
    assert allergy and all(w.get("source") for w in allergy), warnings


def test_t7_discharge_with_missing_claim_documents(gw):
    """Inpatient invoice without an approved discharge summary: the claim pre-check lists the missing document."""
    nurse, billing = gw("nurse"), gw("billing")
    pid = "P-1009"  # insured
    for a in nurse.get("/bed-ward/admissions", params={"patient_id": pid}).json():
        if a.get("status") == "admitted":
            nurse.post(f"/bed-ward/admissions/{a['id']}/discharge", json={"reason": "cleanup"})
    bed = next(b for w in nurse.get("/bed-ward/wards").json() for b in w["beds_detail"] if b["status"] == "free")
    adm = nurse.post("/bed-ward/admissions", json={"patient_id": pid, "bed_id": bed["id"], "doctor_id": "D-01",
                                                   "department": "general_medicine", "reason": "Observation"}).json()
    assert nurse.post(f"/bed-ward/admissions/{adm['id']}/discharge", json={"reason": "discharged"}).status_code == 200
    inv = wait(lambda: (lambda r: r.json() if r.status_code == 201 else None)(billing.post("/billing/invoices", json={"patient_id": pid, "admission_id": adm["id"]})))
    pre = billing.post("/billing/claims/precheck", json={"invoice_id": inv["id"]}).json()
    assert pre["status"] == "needs_info"
    assert any(f["rule"] == "CLM-002" and f["type"] == "missing" for f in pre["findings"]), pre["findings"]
