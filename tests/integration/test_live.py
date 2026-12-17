"""Integration, security and concurrency tests against the running platform (marked `live`).

Covers spec test cases: T1 concurrent booking, event idempotency (duplicate delivery), dead-lettering of
malformed events, role-based access (patient scope, role matrix), token handling (missing / tampered /
expired), gateway protections (body size), audit of patient-record reads, privacy of telemetry (T9)."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from common import auth

pytestmark = pytest.mark.live
ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / ".data"
GW = "http://127.0.0.1:8000/api"
BROKER = "http://127.0.0.1:8020"


def ro(db):
    return sqlite3.connect(f"file:{(DATA / db).as_posix()}?mode=ro", uri=True)


def wait(fn, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.5)
    return fn()


# ------------------------------------------------------------------ T1: double booking under concurrency
def test_t1_twenty_parallel_bookings_one_wins(gw):
    slots = []
    for ahead in range(3, 14):  # first day with free slots (no clinics on Sundays)
        day = (date.today() + timedelta(days=ahead)).isoformat()
        slots = gw("reception").get("/appointment/slots", params={"department": "orthopaedics", "date": day}).json()
        if slots:
            break
    slot = slots[-1]["slot_id"]
    patients = [f"P-{1005 + i}" for i in range(20)]

    def book(pid):
        return gw("reception").post("/appointment/appointments", json={"patient_id": pid, "slot_id": slot, "channel": "reception"}).status_code

    with ThreadPoolExecutor(max_workers=20) as ex:
        codes = list(ex.map(book, patients))
    assert codes.count(201) == 1, codes
    assert codes.count(409) == 19, codes
    errs = gw("reception").post("/appointment/appointments", json={"patient_id": "P-1030", "slot_id": slot}).json()
    assert errs["error"]["code"] in ("DB_CONFLICT", "SLOT_TAKEN")


# ------------------------------------------------------------------ events: idempotent consumers, dead-lettering
def test_duplicate_event_delivery_is_processed_once(gw):
    sfx = uuid.uuid4().hex[:5]
    pid = gw("reception").post("/patient/patients", json={"first_name": "Idem", "last_name": f"Potent{sfx}", "dob": "1990-01-01", "sex": "M",
                                                          "phone": f"+91-97{sfx[:3]}-1{sfx}"[:16], "consent": {"treatment": True, "data_processing": True, "reminders": True}}).json()["id"]
    row = wait(lambda: ro("patient.db").execute("SELECT payload FROM outbox WHERE event_type='PatientRegistered' AND payload LIKE ?", (f"%{pid}%",)).fetchone())
    env = json.loads(row[0])
    wait(lambda: ro("notification.db").execute("SELECT 1 FROM processed_events WHERE event_id=?", (env["event_id"],)).fetchone())
    # redeliver the SAME event with a new transport message id (bypasses broker duplicate detection)
    r = httpx.post(f"{BROKER}/topics/patient-events/messages", json={"message_id": uuid.uuid4().hex, "body": env})
    assert r.status_code == 200
    time.sleep(4)
    for db in ("notification.db", "billing.db", "emr.db"):
        n = ro(db).execute("SELECT COUNT(*) FROM processed_events WHERE event_id=?", (env["event_id"],)).fetchone()[0]
        assert n == 1, db
    welcomes = ro("notification.db").execute("SELECT COUNT(*) FROM notifications WHERE recipient_id=? AND template='welcome'", (pid,)).fetchone()[0]
    assert welcomes == 1


def test_malformed_event_goes_to_dead_letter_queue():
    before = {(s["topic"], s["subscription"]): s["dead_letter"] for s in httpx.get(f"{BROKER}/stats").json()["subscriptions"]}
    httpx.post(f"{BROKER}/topics/pharmacy-events/raw", json={"event_type": "StockBelowReorderLevel", "data": "broken"})
    time.sleep(4)
    after = {(s["topic"], s["subscription"]): s["dead_letter"] for s in httpx.get(f"{BROKER}/stats").json()["subscriptions"]}
    grew = [k for k, v in after.items() if k[0] == "pharmacy-events" and v > before.get(k, 0)]
    assert grew, "malformed message should be dead-lettered by at least one consumer"
    for topic, sub in grew:
        dl = httpx.get(f"{BROKER}/subscriptions/{topic}/{sub}/deadletter").json()
        assert dl and dl[-1].get("reason")
        httpx.post(f"{BROKER}/subscriptions/{topic}/{sub}/deadletter/purge")


# ------------------------------------------------------------------ security
def test_missing_token_is_401():
    r = httpx.get(f"{GW}/patient/patients/P-1001")
    assert r.status_code == 401 and r.json()["error"]["code"] in ("AUTH_REQUIRED", "AUTH_INVALID")


def test_tampered_and_expired_tokens_are_401():
    good = auth.issue_token("u1", "patient", patient_id="P-1001")
    h, b, s = good.split(".")
    for tok in (f"{h}.{b}.{s[:-4]}AAAA", auth.issue_token("u1", "patient", patient_id="P-1001", ttl_min=-1)):
        assert httpx.get(f"{GW}/patient/patients/P-1001", headers={"authorization": "Bearer " + tok}).status_code == 401


def test_patient_can_only_read_own_record(gw):
    assert gw("patient").get("/patient/patients/P-1001").status_code == 200
    assert gw("patient").get("/patient/patients/P-1002").status_code == 403
    assert gw("patient").get("/lab/patients/P-1002/results").status_code == 403
    assert gw("patient2").get("/billing/invoices", params={"patient_id": "P-1001"}).json() == [] or \
        all(i["patient_id"] == "P-1002" for i in gw("patient2").get("/billing/invoices", params={"patient_id": "P-1001"}).json())


@pytest.mark.parametrize("user,method,path,body", [
    ("patient", "GET", "/emr/encounters", None),
    ("patient", "POST", "/emr/prescriptions", {"encounter_id": "E-X", "items": [{"drug_id": "DR-004", "dose_mg": 500, "frequency_per_day": 1, "days": 1}]}),
    ("receptionist_like", "GET", "/emr/encounters", None),
    ("nurse", "POST", "/pharmacy/dispense", {"prescription_id": "RX-X"}),
    ("lab", "POST", "/billing/invoices", {"patient_id": "P-1001"}),
    ("billing", "GET", "/emr/encounters", None),
    ("doctor", "GET", "/ops/overview", None),
    ("pharmacist", "POST", "/bed-ward/admissions", {"patient_id": "P-1001", "bed_id": "GEN-A-01"}),
])
def test_role_matrix_denies(gw, user, method, path, body):
    user = "reception" if user == "receptionist_like" else user
    r = gw(user).request(method, path, json=body)
    assert r.status_code == 403, (user, path, r.status_code, r.text[:200])


def test_only_clinicians_change_allergies(gw):
    r = gw("reception").put("/patient/patients/P-1003", json={"allergies": ["latex"]})
    assert r.status_code == 403


def test_oversized_body_rejected(gw):
    r = gw("reception").post("/patient/patients", content=b"x" * 1_100_000, headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_injection_strings_are_data_not_queries(gw):
    r = gw("reception").get("/patient/patients", params={"q": "' OR 1=1 --"})
    assert r.status_code == 200 and r.json()["items"] == []


def test_record_reads_are_audited(gw):
    gw("doctor").get("/emr/patients/P-1004/record")
    from common.privacy import patient_ref
    rows = wait(lambda: ro("emr.db").execute("SELECT action, role FROM audit_log WHERE patient_ref=? ORDER BY id DESC LIMIT 1",
                                             (patient_ref("P-1004"),)).fetchone())
    assert rows and rows[1] == "doctor" and rows[0].startswith("read")


def test_telemetry_contains_no_names_or_contacts(gw):
    """T9: search every log record, span and metric of the last day for seeded names and phone numbers."""
    patients = json.loads((ROOT / "data" / "seed" / "patients.json").read_text())[:12]
    for p in patients:
        for term in (p["last_name"], p["phone"]):
            hits = gw("sre").get("/ops/search", params={"q_": term}).json()
            assert sum(hits.get(k, 0) for k in ("logs", "spans", "metrics")) == 0, (term, hits)
