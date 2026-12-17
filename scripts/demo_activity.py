"""Generate a realistic slice of hospital activity through the public API (synthetic data only), so every
workspace has something to show in a live demo: bookings across departments, a waiting room, pending lab
orders, a prescription with a safety warning, an unacknowledged critical value, inpatients, a discharge
summary and a claim waiting for approval, and a released result for the demo patient.

    python scripts/demo_activity.py           # platform must be running
"""
from __future__ import annotations

import random
import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests" / "e2e"))
from scenarios import call, wait_for  # noqa: E402

random.seed(7)
TOMORROW = (date.today() + timedelta(days=1)).isoformat()


def step(msg):
    print(f"- {msg}")


def bookings():
    pats = [f"P-{1003 + i}" for i in range(18)]
    deps = ["general_medicine", "cardiology", "dermatology", "orthopaedics", "paediatrics", "ent"]
    n = 0
    for i, pid in enumerate(pats):
        dep = deps[i % len(deps)]
        try:
            slots = call("GET", "/appointment/slots", "reception", params={"department": dep, "date": TOMORROW})[0]
            if slots:
                call("POST", "/appointment/appointments", "reception", json={"patient_id": pid, "slot_id": random.choice(slots[:12])["slot_id"],
                                                                         "channel": random.choice(["reception", "portal"])}, expect=(201, 409))
                n += 1
        except AssertionError:
            pass
    step(f"{n} bookings for tomorrow across {len(deps)} departments")


def waiting_room():
    encs = []
    for pid, dep in [("P-1021", "general_medicine"), ("P-1022", "general_medicine"), ("P-1023", "general_medicine"), ("P-1024", "ent")]:
        call("POST", "/appointment/walkins", "reception", json={"patient_id": pid, "department": dep, "doctor_id": "D-01" if dep == "general_medicine" else None})[0]
        encs.append(wait_for(lambda p=pid: call("GET", "/emr/encounters", "nurse", params={"patient_id": p, "status": "open"})[0])[0])
    for e, sym in zip(encs, ["fever and sore throat for 3 days", "lower back pain after lifting, no numbness", "dry cough for a week, mild",
                             "ear ache and blocked ear for 2 days"]):
        call("POST", f"/emr/encounters/{e['id']}/vitals", "nurse", json={"bp_sys": random.randint(112, 138), "bp_dia": random.randint(70, 88),
                                                                        "hr": random.randint(70, 98), "temp_c": round(random.uniform(36.6, 38.6), 1), "spo2": random.randint(95, 99)})
        call("POST", "/agents/tasks/triage", "nurse", json={"symptoms": sym, "age": random.randint(20, 70), "encounter_id": e["id"], "save": True})
    step("4 walk-ins checked in, vitals recorded, AI triage saved")
    return encs


def lab_and_pharmacy(encs):
    e = encs[0]
    call("PUT", f"/emr/encounters/{e['id']}/diagnosis", "doctor", json={"code": "J02.9", "text": "Acute pharyngitis", "plan": "Symptomatic care, review in 1 week",
                                                                       "complaint": "Fever and sore throat"})
    call("POST", f"/emr/encounters/{e['id']}/orders", "doctor", json={"tests": ["WBC", "PLT"]})
    call("POST", f"/emr/encounters/{encs[1]['id']}/orders", "doctor", json={"tests": ["HB", "GLU"]})
    rx = call("POST", "/emr/prescriptions", "doctor", json={"encounter_id": encs[2]["id"], "items": [
        {"drug_id": "DR-007", "dose_mg": 5, "frequency_per_day": 1, "days": 10}, {"drug_id": "DR-005", "dose_mg": 400, "frequency_per_day": 3, "days": 5}]})[0]
    call("POST", "/emr/prescriptions", "doctor", json={"encounter_id": encs[3]["id"], "items": [{"drug_id": "DR-004", "dose_mg": 500, "frequency_per_day": 3, "days": 3}]})
    step(f"2 lab orders pending, 2 prescriptions in the pharmacy queue ({rx['id']} has an interaction)")


def critical():
    enc = call("POST", "/emr/encounters", "doctor", json={"patient_id": "P-1030", "complaint": "Palpitations and weakness", "department": "general_medicine"})[0]
    o = call("POST", f"/emr/encounters/{enc['id']}/orders", "doctor", json={"tests": ["K", "NA"]})[0]
    wait_for(lambda: [x for x in call("GET", "/lab/orders", "lab")[0] if x["id"] == o["id"]])
    call("POST", f"/lab/orders/{o['id']}/results", "lab", json={"results": [{"test": "K", "value": 6.8}, {"test": "NA", "value": 138}]})
    step("critical potassium 6.8 -> doctor paged, explanation awaiting approval")


def released_result_for_demo_patient():
    enc = call("POST", "/emr/encounters", "doctor", json={"patient_id": "P-1001", "complaint": "Routine review", "department": "general_medicine"})[0]
    o = call("POST", f"/emr/encounters/{enc['id']}/orders", "doctor", json={"tests": ["HB", "GLU", "CREAT"]})[0]
    wait_for(lambda: [x for x in call("GET", "/lab/orders", "lab")[0] if x["id"] == o["id"]])
    call("POST", f"/lab/orders/{o['id']}/results", "lab", json={"results": [{"test": "HB", "value": 11.2}, {"test": "GLU", "value": 104}, {"test": "CREAT", "value": 0.9}]})
    apr = wait_for(lambda: [a for a in call("GET", "/agents/approvals", "doctor")[0] if a["kind"] == "lab_explanation" and o["id"] in a["title"]])[0]
    call("POST", f"/agents/approvals/{apr['id']}/decision", "doctor", json={"decision": "approved", "final_text": apr["preview"]})
    call("POST", f"/emr/encounters/{enc['id']}/close", "doctor")
    step("P-1001 has a released, doctor-approved result explanation")


def inpatients():
    wards = call("GET", "/bed-ward/wards", "nurse")[0]
    free = [b["id"] for w in wards for b in w["beds_detail"] if b["status"] == "free"]
    for bed in [b for b in free if b.startswith("GEN-B")][:6] + [b for b in free if b.startswith("ICU")][:3]:
        pid = f"P-10{random.randint(31, 40)}"
        call("POST", "/bed-ward/admissions", "nurse", json={"patient_id": pid, "bed_id": bed, "doctor_id": "D-01", "department": "general_medicine",
                                                           "reason": "Observation"}, expect=(201, 409))
    for w in wards:
        for b in w["beds_detail"]:
            if b["status"] == "cleaning":
                call("PUT", f"/bed-ward/beds/{b['id']}", "nurse", json={"status": "free"}, expect=(200, 409, 422))
    step("inpatients admitted to General Ward B and ICU")


def billing():
    invs = call("GET", "/billing/invoices", "billing")[0]
    if invs:
        call("POST", "/agents/tasks/precheck_claim", "billing", json={"invoice_id": invs[0]["id"]})
    step("claim pre-check run; submission awaiting the billing officer's approval")


def main():
    t0 = time.time()
    for fn in (bookings, lambda: lab_and_pharmacy(waiting_room()), critical, released_result_for_demo_patient, inpatients, billing):
        try:
            fn()
        except AssertionError as e:
            print("  ! skipped:", str(e)[:160])
    print(f"done in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
