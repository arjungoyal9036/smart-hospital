"""Generates README.md for every service and agent from the code's own facts: OpenAPI document
(docs/api), event topology (events/topology.json), ports (common/config.py) and the ownership table below.
Re-run after changing an API or a subscription:  python scripts/gen_service_readmes.py"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common.config import PORTS  # noqa: E402

# component: (folder, owner team, purpose, data owned, autonomy / notes)
C = {
    "identity-service": ("services/identity", "Platform team", "Login, JWT issue/verify, roles and the role matrix; audit of every sign-in and denial.",
                         "users, roles, login audit", "Issues 30-minute HS256 JWTs (Key Vault secret in Azure); lockout after 5 failed logins."),
    "patient-service": ("services/patient", "Front-desk team", "Patient registration, demographics, allergies, consent and the pseudonymous `patient_ref` used in all telemetry.",
                        "patients, allergies, consents", "Only clinical roles can change allergies; patients see only their own record."),
    "doctor-staff-service": ("services/doctor_staff", "Front-desk team", "Departments, doctors, rosters and slot generation (working hours 07:00-21:00).",
                             "departments, doctors, schedules, slot holds", "Public read of departments (availability test)."),
    "appointment-service": ("services/appointment", "Front-desk team", "Booking, rescheduling, cancellation, waitlist, check-in and walk-ins with double-booking protection.",
                            "appointments, waitlist", "Unique (doctor, slot) constraint + row lock: 20 parallel bookings -> exactly one 201."),
    "emr-service": ("services/emr", "Clinical team", "Encounters, vitals, diagnoses, notes, prescriptions, lab orders and discharge summaries (approved drafts only).",
                    "encounters, vitals, notes, prescriptions, summaries", "Drafts from agents are stored as drafts until a doctor approves."),
    "lab-service": ("services/lab", "Diagnostics team", "Lab orders, sample collection, result entry, reference ranges, critical-value detection and acknowledgement.",
                    "lab orders, results, critical alerts", "Publishes CriticalLabValueDetected; acknowledgement time is an SLO."),
    "pharmacy-service": ("services/pharmacy", "Pharmacy team", "Prescription queue, safety-review attachment, dispensing and stock with reorder alerts.",
                         "drugs, stock, dispenses, safety reviews", "Dispense is blocked until a pharmacist resolves agent warnings."),
    "billing-service": ("services/billing", "Finance team", "Charges, invoices, discounts, payments, PDF invoices and insurance claims.",
                        "charges, invoices, payments, claims", "Claim submission needs a billing officer's approval."),
    "bed-ward-service": ("services/bed_ward", "Clinical team", "Wards, beds, admissions, transfers and discharge (saga participant).",
                         "wards, beds, admissions", "Bed allocation is atomic; occupancy feeds the operations dashboard."),
    "notification-service": ("services/notification", "Platform team", "Templated notifications (SMS/email/in-app simulated) with retry, failed-work store and redrive.",
                             "notifications, attempts, failed work", "Provider failure rate is adjustable for drill 4 (`POST /admin/provider`)."),
    "gateway": ("gateway", "Platform team", "Local stand-in for Azure API Management: routing `/api/<api>/...`, JWT validation, per-user throttling, correlation ids; also serves the web UI.",
                "none", "In Azure, APIM sits in front of it and applies the same policies (infra/apim). Incident response: `POST /admin/blocklist` blocks a client address (drill 4; APIM equivalent: `ip-filter`)."),
    "mcp-servers": ("agents/mcp_servers", "AI team", "Model Context Protocol tool servers (JSON-RPC at `/mcp/<server>`) wrapping the business APIs with per-agent allow-lists.",
                    "none (calls services)", "Every tool call is audited with agent, tool and patient_ref."),
    "orchestrator-agent": ("agents/orchestrator", "AI team", "LangGraph supervisor: guards input, routes to a specialist over A2A, guards output, pauses for human approval, executes and audits. Runs the discharge workflow.",
                           "approvals, preferences, runs, graph checkpoints", "L1-L3 routing; approvals expire after 24 h into failed work."),
    "concierge-agent": ("agents/concierge", "AI team", "Patient assistant: booking/rescheduling/cancelling (after explicit confirmation), FAQ from the knowledge base, reminders.",
                        "conversations", "L2: acts only after the patient says yes."),
    "triage-agent": ("agents/triage", "AI team", "Symptom intake: urgency level 1-5, department suggestion, red-flag escalation to a nurse, protocol citations.",
                     "triage runs", "L1: advice to staff only; never diagnoses."),
    "clinical-docs-agent": ("agents/clinical_docs", "AI team", "Drafts SOAP notes and discharge summaries grounded in EMR facts (every sentence cites a fact id).",
                            "drafts", "L1: drafts need doctor approval before they reach the EMR."),
    "lab-results-agent": ("agents/lab_results", "AI team", "Pages the doctor on critical values; drafts plain-language result explanations for patients.",
                          "explanation drafts", "L3 for the critical page (time-critical, idempotent); L1 for explanations (doctor releases)."),
    "pharmacy-safety-agent": ("agents/pharmacy_safety", "AI team", "Checks new prescriptions for interactions, allergies, dose limits and stock; attaches a cited review.",
                              "reviews", "L1: warnings only; the pharmacist decides."),
    "billing-insurance-agent": ("agents/billing_insurance", "AI team", "Explains bills in plain language (reconciled to the invoice) and pre-checks insurance claims.",
                                "claim prechecks", "L2: claim submission needs a billing officer's approval."),
    "operations-agent": ("agents/operations", "AI team", "Daily operations brief: occupancy, waits, lab turnaround, stock, failures - every figure with its source query.",
                         "rolling event windows", "L1: read-only."),
}


def endpoints(comp):
    f = ROOT / "docs" / "api" / f"{comp}.openapi.json"
    if not f.exists():
        return []
    doc = json.loads(f.read_text())
    rows = []
    for p, ops in doc.get("paths", {}).items():
        for m, op in ops.items():
            if m in ("get", "post", "put", "patch", "delete"):
                rows.append((m.upper(), p, (op.get("summary") or "").strip()))
    return rows


def events(comp):
    topo = json.loads((ROOT / "events" / "topology.json").read_text())
    pub = [(t, sorted({e for subs in v["subscriptions"].values() for e in subs})) for t, v in topo["topics"].items() if v["producer"] == comp]
    sub = [(t, v["subscriptions"][comp]) for t, v in topo["topics"].items() if comp in v.get("subscriptions", {})]
    return pub, sub


def render(comp, folder, owner, purpose, data, notes):
    pub, sub = events(comp)
    module = folder.replace("/", ".") + (".app.main:app" if folder.startswith("services/") else ".main:app")
    L = [f"# {comp}", "", purpose, "", "| | |", "|---|---|", f"| Owner | {owner} |", f"| Local port | {PORTS.get(comp, '-')} |",
         f"| Data owned | {data} |", f"| Entry point | `{module}` |", f"| Image | `{folder}/Dockerfile` (build context: repository root) |",
         f"| API document | [docs/api/{comp}.openapi.json]({'../' * (folder.count('/') + 1)}docs/api/{comp}.openapi.json) |", "", f"**Notes:** {notes}", ""]
    if pub or sub:
        L += ["## Events", ""]
        for t, evs in pub:
            L.append(f"- Publishes to `{t}`: {', '.join(f'`{e}`' for e in evs)}")
        for t, evs in sub:
            L.append(f"- Subscribes to `{t}`: {', '.join(f'`{e}`' for e in evs)}")
        L += ["", "Delivery is at-least-once: outbox on publish, peek-lock + `processed_events` table on consume, dead-letter after 5 deliveries. Schemas: `events/schemas/`.", ""]
    eps = endpoints(comp)
    if eps:
        L += ["## Endpoints", "", "| Method | Path | Summary |", "|---|---|---|"] + [f"| {m} | `{p}` | {s} |" for m, p, s in eps] + [""]
    L += ["## Run and test", "", "```bash", "# whole platform (recommended): python scripts/run_local.py", f"uvicorn {module} --port {PORTS.get(comp, 8000)}",
          f"curl localhost:{PORTS.get(comp, 8000)}/health", "pytest tests/unit tests/contract   # from the repository root", "```", "",
          "## Telemetry", "", "OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when "
          "`APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.", ""]
    return "\n".join(L)


if __name__ == "__main__":
    for comp, (folder, *rest) in C.items():
        (ROOT / folder / "README.md").write_text(render(comp, folder, *rest), encoding="utf-8")
        print("wrote", folder + "/README.md")
