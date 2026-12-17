"""Configuration loader (Appendix B keys). Every value comes from the environment; local defaults
let the whole platform run on one machine without Azure. In Azure, secrets arrive as Key Vault
references on the Container App, never from files in Git."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("SH_DATA_DIR", ROOT / ".data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Local port plan (containers all listen on 8000; locally each process gets its own port).
PORTS = {
    "gateway": 8000,
    "identity-service": 8001,
    "patient-service": 8002,
    "doctor-staff-service": 8003,
    "appointment-service": 8004,
    "emr-service": 8005,
    "lab-service": 8006,
    "pharmacy-service": 8007,
    "billing-service": 8008,
    "bed-ward-service": 8009,
    "notification-service": 8010,
    "broker": 8020,
    "telemetry": 8021,
    "mcp-servers": 8030,
    "orchestrator-agent": 8040,
    "concierge-agent": 8041,
    "triage-agent": 8042,
    "clinical-docs-agent": 8043,
    "lab-results-agent": 8044,
    "pharmacy-safety-agent": 8045,
    "billing-insurance-agent": 8046,
    "operations-agent": 8047,
    "supervisor": 8099,
}

# env-var name used to find each component (Appendix B: *_URL, MCP_*_URL, A2A_*_URL)
URL_ENV = {
    "identity-service": "IDENTITY_URL",
    "patient-service": "PATIENT_URL",
    "doctor-staff-service": "DOCTOR_STAFF_URL",
    "appointment-service": "APPOINTMENT_URL",
    "emr-service": "EMR_URL",
    "lab-service": "LAB_URL",
    "pharmacy-service": "PHARMACY_URL",
    "billing-service": "BILLING_URL",
    "bed-ward-service": "BED_WARD_URL",
    "notification-service": "NOTIFICATION_URL",
    "broker": "BROKER_URL",
    "telemetry": "TELEMETRY_URL",
    "mcp-servers": "MCP_URL",
    "orchestrator-agent": "A2A_ORCHESTRATOR_URL",
    "concierge-agent": "A2A_CONCIERGE_URL",
    "triage-agent": "A2A_TRIAGE_URL",
    "clinical-docs-agent": "A2A_CLINICAL_DOCS_URL",
    "lab-results-agent": "A2A_LAB_RESULTS_URL",
    "pharmacy-safety-agent": "A2A_PHARMACY_SAFETY_URL",
    "billing-insurance-agent": "A2A_BILLING_INSURANCE_URL",
    "operations-agent": "A2A_OPERATIONS_URL",
    "supervisor": "SUPERVISOR_URL",
}


def env(key: str, default: str | None = None) -> str | None:
    v = os.getenv(key)
    return v if v not in (None, "") else default


def url_for(component: str) -> str:
    return env(URL_ENV[component], f"http://127.0.0.1:{PORTS[component]}").rstrip("/")


def database_url(service: str) -> str:
    folder = service.replace("-service", "").replace("-", "_")
    return env("DATABASE_URL", f"sqlite:///{(DATA_DIR / (folder + '.db')).as_posix()}")


JWT_SECRET = env("JWT_SECRET", "local-dev-only-secret-change-me-0123456789abcdef")
JWT_ISSUER = env("JWT_ISSUER", "citycare-identity")
JWT_AUDIENCE = env("JWT_AUDIENCE", "smart-hospital")
TOKEN_TTL_MIN = int(env("TOKEN_TTL_MIN", "30"))
PATIENT_REF_HMAC_KEY = env("PATIENT_REF_HMAC_KEY", "local-dev-hmac-key")
EVENT_BUS = env("EVENT_BUS", "local")
LOG_LEVEL = env("LOG_LEVEL", "INFO")
