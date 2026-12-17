"""Unit tests for the shared platform library (no network)."""
from __future__ import annotations

import time

import jwt
import pytest

from common import auth, privacy
from common.events import REQUIRED_FIELDS, make_envelope
from common.http import CircuitBreaker


def test_patient_ref_is_stable_pseudonym_and_never_the_id():
    a, b = privacy.patient_ref("P-1001"), privacy.patient_ref("P-1001")
    assert a == b and a.startswith("p_") and "1001" not in a
    assert privacy.patient_ref("P-1002") != a
    assert privacy.patient_ref(None) is None


def test_scrub_drops_forbidden_keys_and_masks_contacts():
    out = privacy.scrub({"patient_name": "Asha", "contact_phone": "x", "phone": "+91-90000-10000", "note": "clinical text",
                         "detail": "call +91-90000-10000 or a@b.test", "status": 200, "test_name": "Potassium"})
    assert not {"patient_name", "contact_phone", "phone", "note"} & set(out)
    assert "[phone]" in out["detail"] and "[email]" in out["detail"] and out["status"] == 200 and out["test_name"]


def test_token_roundtrip_and_claims():
    tok = auth.issue_token("u1", "doctor", extra={"did": "D-01"})
    claims = auth.decode(tok)
    assert claims["role"] == "doctor" and claims["did"] == "D-01" and claims["sub"] == "u1"


def test_tampered_token_is_rejected():
    tok = auth.issue_token("u1", "patient", patient_id="P-1001")
    head, body, sig = tok.split(".")
    forged = jwt.encode({**auth.decode(tok), "role": "administrator"}, "not-the-secret", algorithm="HS256")
    with pytest.raises(jwt.InvalidTokenError):
        auth.decode(forged)
    with pytest.raises(jwt.InvalidTokenError):
        auth.decode(f"{head}.{body}.{sig[::-1]}")


def test_expired_token_is_rejected():
    tok = auth.issue_token("u1", "nurse", ttl_min=-1)
    with pytest.raises(jwt.ExpiredSignatureError):
        auth.decode(tok)


def test_service_token_has_service_role():
    assert auth.decode(auth.service_token("billing-service"))["role"] == "service"


def test_envelope_has_required_fields_and_pseudonymous_patient():
    env = make_envelope("AppointmentBooked", {"appointment_id": "A-1"}, "appointment-service", "P-1001")
    assert all(k in env for k in REQUIRED_FIELDS)
    assert env["patient_ref"] == privacy.patient_ref("P-1001")
    assert "P-1001" not in str({k: v for k, v in env.items() if k != "data"})


def test_circuit_breaker_opens_then_half_opens():
    cb = CircuitBreaker("dep", threshold=3, reset_after=0.2)
    for _ in range(3):
        assert cb.allow()
        cb.failure()
    assert cb.state == "open" and not cb.allow()
    time.sleep(0.25)
    assert cb.state == "half_open" and cb.allow()
    cb.success()
    assert cb.state == "closed"


def test_span_attributes_are_scrubbed():
    from common.telemetry import safe_attributes
    out = safe_attributes({"patient_name": "Asha", "http.url": "http://x/v1/patients?q=Verma", "status": 200, "detail": "a@b.test", "none": None})
    assert out == {"http.url": "http://x/v1/patients", "status": 200, "detail": "[email]"}
