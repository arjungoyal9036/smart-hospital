"""Pseudonymisation helpers (spec 6.1, 7.12). patient_ref is a keyed hash so support staff can follow
a case without seeing identity. Telemetry scrubbing drops any field that could carry personal data."""
from __future__ import annotations

import hashlib
import hmac
import re

from .config import PATIENT_REF_HMAC_KEY

# Field names that must never reach logs, spans or metric dimensions.
FORBIDDEN_TELEMETRY_KEYS = {
    "name", "full_name", "first_name", "last_name", "phone", "email", "address", "dob",
    "date_of_birth", "insurance_id", "note", "notes", "text", "message_text", "value", "values",
    "prompt", "response", "content", "complaint", "diagnosis", "password", "token", "body",
}

# Any key containing one of these words is dropped too (patient_name, contact_phone, home_address, ...).
FORBIDDEN_KEY_PARTS = {"name", "phone", "email", "address", "dob", "password", "mobile", "aadhaar", "passport"}
SAFE_NAME_KEYS = {"service_name", "test_name", "drug_name", "span_name", "event_name", "template_name", "deployment_name"}


def forbidden_key(key: str) -> bool:
    k = key.lower()
    if k in FORBIDDEN_TELEMETRY_KEYS:
        return True
    if k in SAFE_NAME_KEYS:
        return False
    return bool(set(re.split(r"[._\-]", k)) & FORBIDDEN_KEY_PARTS)


_PHONE = re.compile(r"\+?\d[\d\s\-]{7,}\d")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def patient_ref(patient_id: str | None) -> str | None:
    if not patient_id:
        return None
    digest = hmac.new(PATIENT_REF_HMAC_KEY.encode(), str(patient_id).encode(), hashlib.sha256).hexdigest()
    return "p_" + digest[:10]


def scrub(fields: dict) -> dict:
    """Remove forbidden keys and mask contact-looking strings in what is left."""
    clean = {}
    for k, v in fields.items():
        if forbidden_key(k):
            continue
        if isinstance(v, str):
            v = _EMAIL.sub("[email]", _PHONE.sub("[phone]", v))
        clean[k] = v
    return clean


def mask_text(text: str) -> str:
    return _EMAIL.sub("[email]", _PHONE.sub("[phone]", text or ""))
