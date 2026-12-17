"""MCP servers (Phase 12 step 1). One MCP server per service that agents need, mounted at /mcp/<server>:
appointment, patient (patient-lite), emr (EMR-read + draft writes), lab, pharmacy, billing, notification,
operations (metrics). Speaks MCP's JSON-RPC 2.0 methods (`initialize`, `tools/list`, `tools/call`) over
HTTP. Only curated tools with typed input schemas are exposed; each call goes to the owning service's
REST API WITH THE CALLER'S TOKEN, so the service enforces the caller's role and patient scope (agents
never touch a database). Write tools validate strictly (e.g. booking requires confirmed=true) and the
per-agent allow-list is enforced from the x-agent-name header."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from fastapi import Request

from agents.guardrails import TOOL_ALLOWLIST
from common import telemetry
from common.auth import Caller, caller_from_request
from common.errors import AppError
from common.http import ServiceClient
from common.logging import log
from common.service import create_service

app = create_service("mcp-servers", title="MCP tool servers", description="Curated MCP tools over the microservices.")
S = {k: ServiceClient(v, timeout=8.0) for k, v in {
    "appointment": "appointment-service", "doctor": "doctor-staff-service", "patient": "patient-service",
    "emr": "emr-service", "lab": "lab-service", "pharmacy": "pharmacy-service", "billing": "billing-service",
    "notification": "notification-service", "bed": "bed-ward-service", "telemetry": "telemetry"}.items()}


@dataclass
class TCtx:
    token: str
    agent: str
    caller: Caller

    def h(self):
        return {"x-agent-name": self.agent}


@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    fn: Callable
    write: bool = False


def obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": list(props) if required is None else required, "additionalProperties": False}


STR, INT, BOOL = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}


def need_confirm(a):
    if a.get("confirmed") is not True:
        raise AppError("CONFIRMATION_REQUIRED", "Patient confirmation required before this action", 400)


SERVERS: dict[str, dict[str, Tool]] = {"appointment": {}, "patient": {}, "emr": {}, "lab": {}, "pharmacy": {},
                                       "billing": {}, "notification": {}, "operations": {}}


def tool(server, name, description, schema, write=False):
    def deco(fn):
        SERVERS[server][name] = Tool(name, description, schema, fn, write)
        return fn
    return deco


# ---------------------------------------------------------------------------------- appointment
@tool("appointment", "list_departments", "List hospital departments (public).", obj({}))
def _deps(a, c):
    return S["doctor"].get("/v1/departments", token=c.token)


@tool("appointment", "search_slots", "Return free appointment slots for a department on a date (YYYY-MM-DD).",
      obj({"department": STR, "date": STR}))
def _search(a, c):
    return S["appointment"].get("/v1/slots", params={"department": a["department"], "date": a["date"]}, token=c.token, headers=c.h())


@tool("appointment", "book_appointment", "Book a slot. Only allowed when the patient has explicitly confirmed.",
      obj({"slot_id": STR, "patient_id": STR, "confirmed": BOOL}), write=True)
def _book(a, c):
    need_confirm(a)
    return S["appointment"].post("/v1/appointments", json={"patient_id": a["patient_id"], "slot_id": a["slot_id"],
                                                           "channel": "agent"}, token=c.token, headers=c.h())


@tool("appointment", "reschedule", "Move an appointment to another free slot (requires confirmation).",
      obj({"appointment_id": STR, "slot_id": STR, "confirmed": BOOL}), write=True)
def _resched(a, c):
    need_confirm(a)
    return S["appointment"].put(f"/v1/appointments/{a['appointment_id']}", json={"slot_id": a["slot_id"]}, token=c.token, headers=c.h())


@tool("appointment", "cancel", "Cancel an appointment (requires confirmation).",
      obj({"appointment_id": STR, "confirmed": BOOL}), write=True)
def _cancel(a, c):
    need_confirm(a)
    return S["appointment"].post(f"/v1/appointments/{a['appointment_id']}/cancel", token=c.token, headers=c.h())


@tool("appointment", "list_my_appointments", "List the caller's appointments.", obj({"patient_id": STR}))
def _mine(a, c):
    return S["appointment"].get("/v1/appointments", params={"patient_id": a["patient_id"]}, token=c.token, headers=c.h())["items"]


@tool("appointment", "join_waitlist", "Put the patient on the waiting list for a department and day.",
      obj({"patient_id": STR, "department": STR, "day": STR}), write=True)
def _wait(a, c):
    return S["appointment"].post("/v1/waitlist", json=a, token=c.token, headers=c.h())


@tool("appointment", "get_waiting_times", "Today's appointment aggregates and waiting times by department.", obj({}))
def _waits(a, c):
    return S["appointment"].get("/v1/stats/today", token=c.token, headers=c.h())


# ---------------------------------------------------------------------------------- patient-lite
@tool("patient", "get_patient_contact", "Preferred reminder channel for the patient (address is masked).",
      obj({"patient_id": STR}))
def _contact(a, c):
    r = S["patient"].get(f"/v1/patients/{a['patient_id']}/contact", token=c.token, headers=c.h())
    return {"patient_id": r["patient_id"], "channel": r["channel"], "reminders_consent": r["reminders_consent"],
            "address_masked": ("***" + r["address"][-4:]) if r.get("address") else None}


@tool("patient", "get_allergies", "Recorded allergies for a patient.", obj({"patient_id": STR}))
def _allergies(a, c):
    return {"patient_id": a["patient_id"],
            "allergies": S["patient"].get(f"/v1/patients/{a['patient_id']}", token=c.token, headers=c.h()).get("allergies", [])}


# ---------------------------------------------------------------------------------- EMR
@tool("emr", "get_encounter", "Encounter with vitals, notes, orders and prescriptions.", obj({"encounter_id": STR}))
def _enc(a, c):
    return S["emr"].get(f"/v1/encounters/{a['encounter_id']}", token=c.token, headers=c.h())


@tool("emr", "get_orders", "Lab orders of an encounter.", obj({"encounter_id": STR}))
def _orders(a, c):
    return S["emr"].get(f"/v1/encounters/{a['encounter_id']}", token=c.token, headers=c.h())["orders"]


@tool("emr", "get_results", "Result references of an encounter's orders.", obj({"encounter_id": STR}))
def _results(a, c):
    return [r for o in S["emr"].get(f"/v1/encounters/{a['encounter_id']}", token=c.token, headers=c.h())["orders"]
            for r in (o["results"] or [])]


@tool("emr", "get_summary_sources", "Structured, source-referenced facts for a summary.",
      obj({"encounter_id": STR, "admission_id": STR}, required=[]))
def _sources(a, c):
    return S["emr"].get("/v1/summary-sources", params={k: v for k, v in a.items() if v}, token=c.token, headers=c.h())


@tool("emr", "save_summary_draft", "Save an AI summary as DRAFT (never final).",
      obj({"kind": STR, "patient_id": STR, "encounter_id": STR, "admission_id": STR, "draft": STR,
           "sources": {"type": "array", "items": STR}, "approval_ref": STR}, required=["kind", "patient_id", "draft"]), write=True)
def _save_draft(a, c):
    return S["emr"].post("/v1/summaries/draft", json=a, token=c.token, headers=c.h())


@tool("emr", "approve_summary", "Record the doctor's decision on a summary draft.",
      obj({"summary_id": STR, "final_text": STR, "decision": STR}), write=True)
def _approve_summary(a, c):
    return S["emr"].post(f"/v1/summaries/{a['summary_id']}/decision",
                         json={"final_text": a["final_text"], "decision": a["decision"]}, token=c.token, headers=c.h())


@tool("emr", "get_vitals", "Latest vital signs for a patient.", obj({"patient_id": STR}))
def _vitals(a, c):
    return S["emr"].get(f"/v1/patients/{a['patient_id']}/vitals/latest", token=c.token, headers=c.h())


@tool("emr", "create_triage_note", "Store an AI triage suggestion on an encounter (labelled AI-generated).",
      obj({"encounter_id": STR, "urgency": STR, "department": STR, "red_flag": BOOL}), write=True)
def _triage_note(a, c):
    return S["emr"].post(f"/v1/encounters/{a['encounter_id']}/triage", json={k: a[k] for k in ("urgency", "department", "red_flag")},
                         token=c.token, headers=c.h())


@tool("emr", "get_medications", "Recent prescriptions of a patient.", obj({"patient_id": STR}))
def _meds(a, c):
    return S["emr"].get(f"/v1/patients/{a['patient_id']}/medications", token=c.token, headers=c.h())


# ---------------------------------------------------------------------------------- lab
@tool("lab", "get_result", "A lab result with its reference range.", obj({"result_id": STR}))
def _result(a, c):
    return S["lab"].get(f"/v1/lab/results/{a['result_id']}", token=c.token, headers=c.h())


@tool("lab", "get_order", "A lab order with its results.", obj({"order_id": STR}))
def _order(a, c):
    return S["lab"].get(f"/v1/lab/orders/{a['order_id']}", token=c.token, headers=c.h())


@tool("lab", "get_reference_range", "Reference and critical range for a test code.", obj({"code": STR}))
def _ref(a, c):
    return S["lab"].get(f"/v1/lab/reference/{a['code']}", token=c.token, headers=c.h())


@tool("lab", "save_explanation_draft", "Save a patient-friendly explanation as DRAFT for doctor release.",
      obj({"order_id": STR, "draft": STR, "sources": {"type": "array", "items": STR}, "approval_ref": STR},
          required=["order_id", "draft"]), write=True)
def _ex(a, c):
    return S["lab"].post(f"/v1/lab/orders/{a['order_id']}/explanation",
                         json={k: a.get(k) for k in ("draft", "sources", "approval_ref") if a.get(k) is not None},
                         token=c.token, headers=c.h())


@tool("lab", "mark_critical_notified", "Record that the doctor was notified of a critical value.", obj({"alert_id": STR}), write=True)
def _notified(a, c):
    return S["lab"].post(f"/v1/lab/critical/{a['alert_id']}/notified", token=c.token, headers=c.h())


@tool("lab", "release_explanation", "Doctor releases (or rejects) a patient explanation.",
      obj({"explanation_id": STR, "final_text": STR, "decision": STR}), write=True)
def _release(a, c):
    return S["lab"].post(f"/v1/lab/explanations/{a['explanation_id']}/decision",
                         json={"final_text": a["final_text"], "decision": a["decision"]}, token=c.token, headers=c.h())


# ---------------------------------------------------------------------------------- pharmacy
@tool("pharmacy", "get_prescription", "Prescription as issued (EMR) with items.", obj({"prescription_id": STR}))
def _rx(a, c):
    return S["emr"].get(f"/v1/prescriptions/{a['prescription_id']}", token=c.token, headers=c.h())


@tool("pharmacy", "list_drugs", "Drug catalogue with class and maximum daily dose.", obj({}))
def _drugs(a, c):
    return S["pharmacy"].get("/v1/pharmacy/drugs", token=c.token, headers=c.h())


@tool("pharmacy", "check_stock", "Stock levels for drug ids.", obj({"drug_ids": {"type": "array", "items": STR}}))
def _stock(a, c):
    rows = S["pharmacy"].get("/v1/stock", token=c.token, headers=c.h())
    return [r for r in rows if r["id"] in set(a["drug_ids"])]


@tool("pharmacy", "get_stock_alerts", "Drugs at or below their reorder level.", obj({}))
def _stock_alerts(a, c):
    return S["pharmacy"].get("/v1/stock/alerts", token=c.token, headers=c.h())


@tool("pharmacy", "attach_safety_review", "Attach the safety review (warnings with sources) to the verification queue.",
      obj({"prescription_id": STR, "warnings": {"type": "array"}, "checked": {"type": "array"}}), write=True)
def _attach(a, c):
    return S["pharmacy"].post(f"/v1/pharmacy/prescriptions/{a['prescription_id']}/safety-review",
                              json={"warnings": a["warnings"], "checked": a.get("checked", [])}, token=c.token, headers=c.h())


# ---------------------------------------------------------------------------------- billing
@tool("billing", "get_invoice", "Invoice with items.", obj({"invoice_id": STR}))
def _inv(a, c):
    return S["billing"].get(f"/v1/invoices/{a['invoice_id']}", token=c.token, headers=c.h())


@tool("billing", "list_invoices", "Invoices of a patient.", obj({"patient_id": STR}))
def _invs(a, c):
    return S["billing"].get("/v1/invoices", params={"patient_id": a["patient_id"]}, token=c.token, headers=c.h())


@tool("billing", "get_charges", "Unbilled charges of a patient.", obj({"patient_id": STR}))
def _charges(a, c):
    return S["billing"].get("/v1/charges", params={"patient_id": a["patient_id"]}, token=c.token, headers=c.h())


@tool("billing", "precheck_claim", "Run the claim pre-check rules for an invoice.", obj({"invoice_id": STR}))
def _pre(a, c):
    return S["billing"].post("/v1/claims/precheck", json={"invoice_id": a["invoice_id"]}, token=c.token, headers=c.h())


@tool("billing", "submit_claim", "Submit a pre-checked claim (billing officer approval required).", obj({"claim_id": STR}), write=True)
def _submit(a, c):
    return S["billing"].post(f"/v1/claims/{a['claim_id']}/submit", token=c.token, headers=c.h())


@tool("billing", "generate_invoice", "Generate an itemised invoice from unbilled charges.",
      obj({"patient_id": STR, "admission_id": STR}, required=["patient_id"]), write=True)
def _gen(a, c):
    return S["billing"].post("/v1/invoices", json=a, token=c.token, headers=c.h())


# ---------------------------------------------------------------------------------- notification
@tool("notification", "notify_doctor", "Page a doctor (high priority, idempotent).",
      obj({"doctor_id": STR, "template": STR, "params": {"type": "object"}, "idempotency_key": STR}), write=True)
def _notify_doc(a, c):
    return S["notification"].post("/v1/notifications", json={"recipient_type": "doctor", "recipient_id": a["doctor_id"],
                                                             "template": a["template"], "params": a["params"], "channel": "app",
                                                             "priority": "high", "idempotency_key": a["idempotency_key"]},
                                  token=c.token, headers=c.h())


@tool("notification", "notify_nurse", "Alert the ward/triage desk immediately.",
      obj({"text": STR, "idempotency_key": STR}), write=True)
def _notify_nurse(a, c):
    return S["notification"].post("/v1/notifications", json={"recipient_type": "role", "recipient_id": "ward_desk",
                                                             "template": "generic", "params": {"text": a["text"]},
                                                             "channel": "app", "priority": "high",
                                                             "idempotency_key": a["idempotency_key"]}, token=c.token, headers=c.h())


@tool("notification", "send_patient_message", "Send a templated message to a patient.",
      obj({"patient_id": STR, "template": STR, "text": STR, "idempotency_key": STR}), write=True)
def _msg(a, c):
    return S["notification"].post("/v1/notifications", json={"recipient_type": "patient", "recipient_id": a["patient_id"],
                                                             "template": a["template"], "params": {"text": a["text"]},
                                                             "idempotency_key": a["idempotency_key"]}, token=c.token, headers=c.h())


# ---------------------------------------------------------------------------------- operations metrics
@tool("operations", "query_metrics", "Aggregate a platform metric (sum | hist | latest) over a window, grouped by a dimension.",
      obj({"name": STR, "minutes": INT, "by": STR, "agg": STR}))
def _q(a, c):
    return S["telemetry"].get("/api/metrics/query", params=a, token=c.token, headers=c.h())


@tool("operations", "get_occupancy", "Bed occupancy by ward.", obj({}))
def _occ(a, c):
    return S["bed"].get("/v1/occupancy", token=c.token, headers=c.h())


# ---------------------------------------------------------------------------------- JSON-RPC endpoint
@app.post("/mcp/{server}")
async def mcp(server: str, request: Request):
    body = await request.json()
    rid, method, params = body.get("id"), body.get("method"), body.get("params") or {}
    if server not in SERVERS:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "unknown server"}}
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-06-18", "serverInfo": {"name": f"{server}-mcp", "version": "1.0.0"},
                                                        "capabilities": {"tools": {"listChanged": False}}}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": [
            {"name": t.name, "description": t.description, "inputSchema": t.schema,
             "annotations": {"readOnlyHint": not t.write}} for t in SERVERS[server].values()]}}
    if method != "tools/call":
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}}
    name, args = params.get("name"), params.get("arguments") or {}
    t = SERVERS[server].get(name)
    if not t:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"unknown tool {name}"}}
    try:
        caller = caller_from_request(request)
    except AppError as e:
        return _err(rid, e)
    agent = request.headers.get("x-agent-name", "unknown")
    with telemetry.span("tool.call", tool=name, agent=agent, server=server, role=caller.role) as sp:
        if name not in TOOL_ALLOWLIST.get(agent, set()):
            telemetry.counter("sh.agent.guardrail_blocks", agent=agent, rule="tool_not_allowed")
            log("tool.denied", "WARNING", error_code="GUARDRAIL_BLOCKED", tool=name, agent=agent)
            sp.set_attribute("status", "denied")
            return _err(rid, AppError("GUARDRAIL_BLOCKED", f"tool {name} is not on {agent}'s allow-list", 403))
        missing = [k for k in t.schema.get("required", []) if k not in args]
        if missing:
            return _err(rid, AppError("VALIDATION_ERROR", f"missing arguments: {', '.join(missing)}", 422))
        try:
            res = t.fn(args, TCtx(caller.token, agent, caller))
            sp.set_attribute("status", "ok")
            telemetry.counter("sh.mcp.calls", tool=name, status="ok")
            log("tool.called", tool=name, agent=agent, write=t.write)
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": f"{name} ok"}],
                                                            "structuredContent": res, "isError": False}}
        except AppError as e:
            sp.set_attribute("status", "error")
            telemetry.counter("sh.mcp.calls", tool=name, status="error")
            return _err(rid, e)


def _err(rid, e: AppError):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": e.message,
                                                    "data": {"code": e.code, "status": e.status}}}
