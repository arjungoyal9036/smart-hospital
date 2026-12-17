"""Synthetic data plan (Phase 1 step 5). Deterministic (fixed seed) so every environment gets the same
fictional hospital: departments, doctors, patients, drugs, lab tests with reference/critical ranges,
wards and beds, and one sign-in user per persona. NOTHING here is real patient data.

    python data/generate_synthetic.py      -> writes data/seed/*.json
"""
from __future__ import annotations

import json
import random
from pathlib import Path

SEED = 20261217
OUT = Path(__file__).resolve().parent / "seed"
PASSWORD = "CityCare@2026"  # synthetic accounts only; documented in README

FIRST = ["Aarav", "Diya", "Kabir", "Meera", "Rohan", "Ananya", "Vihaan", "Isha", "Arjun", "Saanvi", "Dev", "Tara",
         "Nikhil", "Leela", "Omar", "Priya", "Samir", "Zoya", "Kiran", "Neel", "Riya", "Farhan", "Asha", "Yash",
         "Mira", "Ishaan", "Anika", "Rahul", "Sana", "Varun"]
LAST = ["Kapoor", "Menon", "Rao", "Iyer", "Shah", "Das", "Nair", "Bose", "Khanna", "Pillai", "Verma", "Joshi",
        "Reddy", "Sethi", "Ghosh", "Mehta", "Chawla", "Kulkarni", "Banerjee", "Patel"]

DEPARTMENTS = [
    ("general_medicine", "General Medicine", "Block A, Ground floor"),
    ("dermatology", "Dermatology", "Block B, First floor"),
    ("cardiology", "Cardiology", "Block C, Second floor"),
    ("orthopaedics", "Orthopaedics", "Block D, Ground floor"),
    ("paediatrics", "Paediatrics", "Block B, Ground floor"),
    ("ent", "ENT", "Block A, First floor"),
    ("gynaecology", "Gynaecology", "Block D, First floor"),
    ("neurology", "Neurology", "Block C, First floor"),
    ("emergency", "Emergency", "Main building, 24 hours"),
]

DRUGS = [  # id, name, class, strength, unit price INR, stock, reorder level, max daily mg, category
    ("DR-001", "Amoxicillin 500 mg", "penicillin", 500, 12, 400, 100, 3000, "antibiotic"),
    ("DR-002", "Azithromycin 500 mg", "macrolide", 500, 35, 150, 40, 500, "antibiotic"),
    ("DR-003", "Clarithromycin 500 mg", "macrolide", 500, 40, 60, 30, 1000, "antibiotic"),
    ("DR-004", "Paracetamol 500 mg", "analgesic", 500, 2, 900, 200, 4000, "analgesic"),
    ("DR-005", "Ibuprofen 400 mg", "nsaid", 400, 4, 500, 120, 2400, "analgesic"),
    ("DR-006", "Aspirin 75 mg", "antiplatelet", 75, 3, 300, 80, 325, "cardiac"),
    ("DR-007", "Warfarin 5 mg", "anticoagulant", 5, 9, 80, 30, 10, "cardiac"),
    ("DR-008", "Atorvastatin 20 mg", "statin", 20, 15, 260, 60, 80, "cardiac"),
    ("DR-009", "Simvastatin 20 mg", "statin", 20, 10, 140, 40, 40, "cardiac"),
    ("DR-010", "Metformin 500 mg", "biguanide", 500, 5, 600, 150, 2550, "diabetes"),
    ("DR-011", "Lisinopril 10 mg", "ace_inhibitor", 10, 8, 220, 60, 40, "cardiac"),
    ("DR-012", "Spironolactone 25 mg", "potassium_sparing_diuretic", 25, 11, 90, 30, 100, "cardiac"),
    ("DR-013", "Sertraline 50 mg", "ssri", 50, 18, 120, 30, 200, "neuro"),
    ("DR-014", "Tramadol 50 mg", "opioid", 50, 14, 70, 25, 400, "analgesic"),
    ("DR-015", "Cetirizine 10 mg", "antihistamine", 10, 3, 500, 100, 10, "allergy"),
    ("DR-016", "Co-trimoxazole 960 mg", "sulfonamide", 960, 9, 110, 30, 1920, "antibiotic"),
    ("DR-017", "Salbutamol inhaler", "beta_agonist", 100, 140, 45, 20, 800, "respiratory"),
    ("DR-018", "Omeprazole 20 mg", "ppi", 20, 6, 350, 80, 40, "gastro"),
    ("DR-019", "Hydrocortisone cream 1%", "topical_steroid", 1, 85, 25, 20, 1000, "dermatology"),
    ("DR-020", "Insulin glargine 100 IU/ml", "insulin", 100, 650, 18, 15, 100, "diabetes"),
]

LAB_TESTS = [  # code, name, group, unit, ref_low, ref_high, crit_low, crit_high, price
    ("HB", "Haemoglobin", "haematology", "g/dL", 12.0, 17.0, 7.0, 20.0, 150),
    ("WBC", "White cell count", "haematology", "x10^9/L", 4.0, 11.0, 2.0, 30.0, 150),
    ("PLT", "Platelets", "haematology", "x10^9/L", 150, 400, 50, 1000, 150),
    ("K", "Potassium", "biochemistry", "mmol/L", 3.5, 5.1, 2.8, 6.2, 220),
    ("NA", "Sodium", "biochemistry", "mmol/L", 135, 145, 120, 160, 220),
    ("GLU", "Glucose (random)", "biochemistry", "mmol/L", 3.9, 7.8, 2.5, 25.0, 120),
    ("CREAT", "Creatinine", "biochemistry", "umol/L", 60, 110, None, 500, 250),
    ("TROP", "Troponin I", "cardiac", "ng/L", 0, 34, None, 100, 900),
    ("HBA1C", "HbA1c", "biochemistry", "%", 4.0, 5.6, None, None, 450),
    ("ALT", "Alanine aminotransferase", "biochemistry", "U/L", 7, 56, None, 1000, 300),
]

WARDS = [("W-GEN-A", "General Ward A", 10, 2500), ("W-GEN-B", "General Ward B", 10, 2500),
         ("W-ICU", "Intensive Care Unit", 6, 12000), ("W-PAED", "Paediatric Ward", 6, 3000),
         ("W-MAT", "Maternity Ward", 6, 3500)]

ALLERGIES = [None, None, None, "penicillin", "sulfonamide", "nsaid", None, "macrolide", None, None]


def main() -> None:
    rnd = random.Random(SEED)
    OUT.mkdir(exist_ok=True)
    depts = [{"id": d, "name": n, "location": loc} for d, n, loc in DEPARTMENTS]
    doctors = []
    i = 1
    for d, _n, _ in DEPARTMENTS:
        for _ in range(2):
            doctors.append({"id": f"D-{i:02d}", "name": f"Dr. {rnd.choice(FIRST)} {rnd.choice(LAST)}", "department": d,
                            "fee": 600 if d != "general_medicine" else 400, "working_days": [0, 1, 2, 3, 4, 5],
                            "sessions": [["09:00", "13:00"], ["14:00", "17:00"]], "slot_minutes": 20})
            i += 1
    patients = []
    for k in range(40):
        fn, ln = rnd.choice(FIRST), rnd.choice(LAST)
        y = rnd.randint(1950, 2018)
        insured = rnd.random() < 0.6
        patients.append({
            "id": f"P-{1001 + k}", "first_name": fn, "last_name": ln,
            "dob": f"{y}-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}", "sex": rnd.choice(["F", "M"]),
            "phone": f"+91-90000-{10000 + k:05d}", "email": f"{fn.lower()}.{ln.lower()}{k}@example.test",
            "address": f"{rnd.randint(1, 200)} Synthetic Street, Demo City",
            "insurance_id": f"INS-{rnd.randint(100000, 999999)}" if insured else None,
            "insurer": rnd.choice(["MockCare Health", "Demo Assure"]) if insured else None,
            "allergies": [a for a in [ALLERGIES[k % len(ALLERGIES)]] if a],
            "consent": {"treatment": True, "data_processing": True, "reminders": rnd.random() < 0.9},
            "preferred_channel": rnd.choice(["sms", "email"]),
        })
    # Make the demo patient memorable for the scenarios
    patients[0].update({"first_name": "Asha", "last_name": "Verma", "allergies": ["penicillin"], "insurance_id": "INS-482913",
                        "insurer": "MockCare Health"})
    patients[1].update({"first_name": "Rohan", "last_name": "Mehta", "allergies": []})
    users = [
        {"username": "patient", "role": "patient", "patient_id": "P-1001", "display": "Asha Verma"},
        {"username": "patient2", "role": "patient", "patient_id": "P-1002", "display": "Rohan Mehta"},
        {"username": "reception", "role": "receptionist", "display": "Front desk - Kavya"},
        {"username": "doctor", "role": "doctor", "doctor_id": "D-01", "display": doctors[0]["name"]},
        {"username": "derm", "role": "doctor", "doctor_id": "D-03", "display": doctors[2]["name"]},
        {"username": "nurse", "role": "nurse", "display": "Nurse Joseph"},
        {"username": "lab", "role": "lab_technician", "display": "Lab - Fatima"},
        {"username": "pharmacist", "role": "pharmacist", "display": "Pharmacist Anil"},
        {"username": "billing", "role": "billing_officer", "display": "Billing - Grace"},
        {"username": "admin", "role": "administrator", "display": "Administrator - Dr. Rao"},
        {"username": "sre", "role": "sre", "display": "SRE on call"},
    ]
    files = {"departments": depts, "doctors": doctors, "patients": patients,
             "drugs": [dict(zip(["id", "name", "drug_class", "strength", "price", "stock", "reorder_level",
                                 "max_daily_mg", "category"], d)) for d in DRUGS],
             "lab_tests": [dict(zip(["code", "name", "group", "unit", "ref_low", "ref_high", "crit_low", "crit_high",
                                     "price"], t)) for t in LAB_TESTS],
             "wards": [{"id": w, "name": n, "beds": b, "daily_rate": r} for w, n, b, r in WARDS],
             "users": users}
    for name, rows in files.items():
        (OUT / f"{name}.json").write_text(json.dumps(rows, indent=2))
    (OUT / "README.md").write_text(
        "# Synthetic seed data\n\nGenerated by `python data/generate_synthetic.py` (seed "
        f"{SEED}). Fictional people only. All seeded accounts use the password `{PASSWORD}`.\n")
    print(f"wrote {len(files)} files to {OUT}")


if __name__ == "__main__":
    main()
