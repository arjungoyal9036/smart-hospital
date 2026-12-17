"""Locust version of the load mix (pip install locust; locust -f tests/load/locustfile.py --host http://localhost:8000
or the Azure APIM URL). Same task weights as tests/load/load_test.py."""
import random
from datetime import date, timedelta

from locust import HttpUser, between, task

DEPTS = ["general_medicine", "cardiology", "dermatology", "orthopaedics", "paediatrics", "ent"]


class HospitalUser(HttpUser):
    wait_time = between(0.2, 0.8)

    def on_start(self):
        self.h = {}
        for u in ("reception", "doctor", "lab", "pharmacist", "nurse", "patient"):
            r = self.client.post("/api/identity/auth/login", json={"username": u, "password": "CityCare@2026"}, name="login")
            self.h[u] = {"authorization": "Bearer " + r.json()["access_token"]}
        self.day = (date.today() + timedelta(days=random.randint(2, 12))).isoformat()

    @task(35)
    def search_and_book(self):
        r = self.client.get("/api/appointment/slots", params={"department": random.choice(DEPTS), "date": self.day}, headers=self.h["reception"], name="GET slots")
        if r.ok and r.json():
            with self.client.post("/api/appointment/appointments", json={"patient_id": f"P-{random.randint(1003, 1040)}", "slot_id": random.choice(r.json())["slot_id"]},
                                  headers=self.h["reception"], name="POST book", catch_response=True) as resp:
                if resp.status_code == 409:
                    resp.success()  # slot taken by another user: expected under contention

    @task(15)
    def read_patient(self):
        self.client.get(f"/api/patient/patients/P-{random.randint(1001, 1040)}", headers=self.h["doctor"], name="GET patient")

    @task(12)
    def worklist(self):
        self.client.get("/api/emr/encounters", params={"status": "open", "mine": True}, headers=self.h["doctor"], name="GET worklist")

    @task(10)
    def lab(self):
        self.client.get("/api/lab/orders", headers=self.h["lab"], name="GET lab orders")

    @task(8)
    def pharmacy(self):
        self.client.get("/api/pharmacy/queue", headers=self.h["pharmacist"], name="GET pharmacy queue")

    @task(8)
    def wards(self):
        self.client.get("/api/bed-ward/wards", headers=self.h["nurse"], name="GET wards")

    @task(5)
    def chat(self):
        self.client.post("/api/agents/chat", json={"text": "What are the visiting hours?"}, headers=self.h["patient"], name="POST agent chat")
