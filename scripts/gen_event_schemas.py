"""Single source of truth for the event contracts: writes events/schemas/*.schema.json (JSON Schema 2020-12)
and docs/event-catalogue.md (producer, topic, consumers, version, fields) from the definitions below and
events/topology.json. Contract tests (tests/contract) validate real events against these files.

    python scripts/gen_event_schemas.py"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S, I, N, B = {"type": "string"}, {"type": "integer"}, {"type": "number"}, {"type": "boolean"}
NS = {"type": ["string", "null"]}
ID = lambda prefix: {"type": "string", "pattern": f"^{prefix}"}  # noqa: E731
ITEM = {"type": "object", "required": ["drug_id", "dose_mg", "frequency_per_day", "days"],
        "properties": {"drug_id": ID("DR-"), "dose_mg": N, "frequency_per_day": I, "days": I, "quantity": I}}

# event -> (producer service, description, required props, optional props)
EVENTS = {
    "PatientRegistered": ("patient-service", "A new patient record was created (after duplicate check and consent).",
                          {"patient_id": ID("P-"), "insured": B, "reminders_consent": B}, {"preferred_channel": NS}),
    "AppointmentBooked": ("appointment-service", "A slot was booked (portal, reception or Concierge Agent).",
                          {"appointment_id": ID("A-"), "doctor_id": ID("D-"), "department": S, "slot": S, "slot_id": S,
                           "channel": {"enum": ["agent", "portal", "reception"]}}, {}),
    "AppointmentRescheduled": ("appointment-service", "An appointment moved to another slot.",
                               {"appointment_id": ID("A-"), "slot": S, "slot_id": S, "previous_slot_id": S}, {"doctor_id": S, "previous_slot": S, "department": S}),
    "AppointmentCancelled": ("appointment-service", "An appointment was cancelled; the slot is offered to the waitlist.",
                             {"appointment_id": ID("A-"), "slot_id": S, "slot": S, "department": S}, {}),
    "WaitlistSlotOffered": ("appointment-service", "A freed slot was offered to the next waitlisted patient.",
                            {"waitlist_id": S, "slot_id": S, "slot": S, "department": S}, {}),
    "PatientCheckedIn": ("appointment-service", "A patient arrived (booked or walk-in); the EMR opens an encounter.",
                         {"appointment_id": ID("A-"), "patient_id": ID("P-"), "department": S, "time": S}, {"doctor_id": NS, "walk_in": B}),
    "AppointmentNoShow": ("appointment-service", "A booked patient did not arrive.", {"appointment_id": ID("A-"), "department": S}, {}),
    "LabOrdered": ("emr-service", "A doctor ordered lab tests.",
                   {"order_id": ID("LO-"), "tests": {"type": "array", "items": S, "minItems": 1}, "encounter_id": ID("E-"), "patient_id": ID("P-")}, {"doctor_id": NS}),
    "PrescriptionIssued": ("emr-service", "A prescription was issued; the pharmacy queue and the Pharmacy Safety Agent pick it up.",
                           {"prescription_id": ID("RX-"), "patient_id": ID("P-"), "encounter_id": ID("E-"), "items": {"type": "array", "items": ITEM, "minItems": 1}}, {}),
    "EncounterClosed": ("emr-service", "The consultation ended; billing raises consultation charges.",
                        {"encounter_id": ID("E-"), "patient_id": ID("P-"), "services": {"type": "array"}}, {"department": NS, "doctor_id": NS, "admission_id": NS}),
    "LabResultReady": ("lab-service", "A verified result is available (one event per test).",
                       {"order_id": ID("LO-"), "result_ref": ID("R-"), "test": S, "abnormal": B, "critical": B, "patient_id": ID("P-")},
                       {"test_group": S, "doctor_id": NS, "price": N}),
    "CriticalLabValueDetected": ("lab-service", "A result is outside the critical range; the Lab Results Agent pages the doctor.",
                                 {"order_id": ID("LO-"), "alert_id": ID("CA-"), "test": S, "value": N, "flag": {"enum": ["critical_low", "critical_high"]},
                                  "doctor_id": S, "patient_id": ID("P-")}, {"unit": S, "result_ref": S}),
    "MedicationDispensed": ("pharmacy-service", "Medicines were handed over; stock reduced and charges raised.",
                            {"prescription_id": ID("RX-"), "dispense_id": ID("DS-"), "patient_id": ID("P-"), "items": {"type": "array", "minItems": 1}}, {"encounter_id": S}),
    "StockBelowReorderLevel": ("pharmacy-service", "A drug fell to or below its reorder level.",
                               {"drug_id": ID("DR-"), "level": I, "reorder_level": I}, {"category": S}),
    "PatientAdmitted": ("bed-ward-service", "A patient was allocated a bed (inpatient stay starts).",
                        {"admission_id": ID("AD-"), "bed_id": S, "ward": S, "patient_id": ID("P-")}, {"doctor_id": NS, "department": NS}),
    "PatientDischarged": ("bed-ward-service", "The inpatient stay ended (or was cancelled - compensation); billing adds bed-days.",
                          {"admission_id": ID("AD-"), "bed_id": S, "ward": S, "days": I, "patient_id": ID("P-"),
                           "reason": {"enum": ["discharged", "cancelled", "transferred_out", "deceased"]}}, {}),
    "InvoiceGenerated": ("billing-service", "An invoice was produced (PDF in Blob Storage).",
                         {"invoice_id": ID("INV-"), "amount": N, "type": {"enum": ["opd", "ipd"]}, "patient_id": ID("P-")}, {"admission_id": NS}),
    "PaymentReceived": ("billing-service", "A payment was recorded against an invoice.",
                        {"invoice_id": ID("INV-"), "amount": N, "method": S, "patient_id": ID("P-")}, {}),
}

ENVELOPE = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "envelope.schema.json", "title": "Event envelope",
    "description": "Every message on Service Bus. `data` never contains names, contact details or clinical free text.",
    "type": "object",
    "required": ["event_id", "event_type", "event_version", "occurred_at", "producer", "correlation_id", "data"],
    "properties": {
        "event_id": {"type": "string", "minLength": 8, "description": "Unique; also the Service Bus MessageId (duplicate detection) and the idempotency key"},
        "event_type": {"enum": sorted(EVENTS)}, "event_version": {"type": "integer", "minimum": 1},
        "occurred_at": {"type": "string", "format": "date-time"}, "producer": {"type": "string"},
        "correlation_id": {"type": "string"}, "traceparent": {"type": ["string", "null"], "description": "W3C trace context, continued by consumers"},
        "patient_ref": {"type": ["string", "null"], "description": "HMAC pseudonym of the patient id (for telemetry); never a name"},
        "data": {"type": "object"},
    },
}


def main():
    topo = json.loads((ROOT / "events" / "topology.json").read_text())
    out = ROOT / "events" / "schemas"
    out.mkdir(parents=True, exist_ok=True)
    (out / "envelope.schema.json").write_text(json.dumps(ENVELOPE, indent=2))
    topic_of, consumers = {}, {}
    for topic, cfg in topo["topics"].items():
        for sub, sc in cfg["subscriptions"].items():
            for et in (sc if isinstance(sc, list) else sc.get("event_types", [])):
                topic_of[et] = topic
                consumers.setdefault(et, []).append(sub)
    rows = []
    for et, (producer, desc, req, opt) in EVENTS.items():
        schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": f"{et}.v1.schema.json", "title": f"{et} (v1) data",
                  "description": desc, "x-producer": producer, "x-topic": topic_of.get(et), "x-consumers": sorted(consumers.get(et, [])),
                  "type": "object", "required": sorted(req), "properties": {**req, **opt}, "additionalProperties": True}
        (out / f"{et}.v1.schema.json").write_text(json.dumps(schema, indent=2))
        rows.append((et, producer, topic_of.get(et, "-"), sorted(consumers.get(et, [])), desc, req, opt))
    md = ["# Event catalogue", "", "Generated by `scripts/gen_event_schemas.py` from the contract definitions and `events/topology.json`.",
          "JSON Schemas: `events/schemas/` (envelope + one data schema per event, version 1). Contract tests: `tests/contract/`.", "",
          "## Envelope", "", "| Field | Meaning |", "|---|---|"]
    md += [f"| `{k}` | {v.get('description', v.get('type', ''))} |" for k, v in ENVELOPE["properties"].items()]
    md += ["", "Delivery rules: transactional outbox in the producer's database; Service Bus duplicate detection on `event_id`; consumers",
           "use peek-lock, record `event_id` in `processed_events` in the same transaction as their side effects (idempotent), retry with",
           "redelivery, and messages that fail validation or exceed `max_delivery_count` (5) go to the subscription's dead-letter queue.",
           "Versioning: additive changes keep the version; breaking changes publish `event_version: 2` side by side until consumers move.", "",
           "## Events", "", "| Event | Producer | Topic | Consumers |", "|---|---|---|---|"]
    md += [f"| [{et}](#{et.lower()}) | {p} | `{t}` | {', '.join(c) or '-'} |" for et, p, t, c, *_ in rows]
    for et, p, t, c, desc, req, opt in rows:
        md += ["", f"### {et}", "", desc, "", f"Producer `{p}` → topic `{t}` → {', '.join(f'`{x}`' for x in c) or 'no subscribers'}. "
               f"Schema: `events/schemas/{et}.v1.schema.json`.", "", "| Field | Type | Required |", "|---|---|---|"]
        for k, v in {**req, **opt}.items():
            typ = v.get("type") or ("enum " + "/".join(v["enum"]) if "enum" in v else "")
            md.append(f"| `{k}` | {typ if isinstance(typ, str) else ' or '.join(typ)} | {'yes' if k in req else 'no'} |")
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "event-catalogue.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"{len(EVENTS)} event schemas + envelope written; docs/event-catalogue.md updated")


if __name__ == "__main__":
    main()
