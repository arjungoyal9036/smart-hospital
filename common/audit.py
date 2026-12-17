"""Append-only audit (spec 6.3): who, what, when, why (role and purpose), from where. Written to the
service's own audit_log table AND to the separate audit sink (never mixed with operational logs)."""
from __future__ import annotations

import time

from . import telemetry
from .context import get_correlation_id
from .logging import log
from .privacy import patient_ref


def audit(session, Audit, caller, action: str, resource: str, patient_id: str | None = None,
          purpose: str | None = None, source: str | None = None, outcome: str = "ok") -> None:
    pref = patient_ref(patient_id)
    role = getattr(caller, "role", None)
    actor = getattr(caller, "user_id", None)
    agent = getattr(caller, "agent", None)
    purpose = purpose or _default_purpose(role, action)
    session.add(Audit(actor=actor, role=role, action=action, resource=resource, patient_ref=pref,
                      purpose=purpose, source=source, correlation_id=get_correlation_id(), agent=agent,
                      outcome=outcome))
    rec = {"action": action, "resource": resource.split("/")[0] if resource else None, "patient_ref": pref,
           "user_role": role, "actor": actor, "purpose": purpose, "agent": agent, "outcome": outcome,
           "service": telemetry.SERVICE_NAME, "correlation_id": get_correlation_id(), "ts": time.time(),
           "source": source}
    telemetry.emit_audit(rec)
    telemetry.counter("sh.audit.events", action=action.split(".")[0], service=telemetry.SERVICE_NAME)
    log("audit.record", audit=True, action=action, patient_ref=pref, purpose=purpose, agent=agent)


def _default_purpose(role, action):
    return {"patient": "self-service", "doctor": "treatment", "nurse": "care", "lab_technician": "diagnostics",
            "pharmacist": "dispensing", "billing_officer": "billing", "receptionist": "registration",
            "administrator": "operations", "service": "system-integration"}.get(role or "", "unspecified")
