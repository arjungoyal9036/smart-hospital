"""Lab Results Agent (AG-4). Event-driven + on demand.

* CriticalLabValueDetected (L3, act within rules): pages the ordering doctor at once (notify_doctor,
  idempotent per alert), records delivery (mark_critical_notified -> sh.lab.critical_alerts{sent}), then
  drafts a patient-friendly explanation.
* LabResultReady with abnormal values: drafts a patient-friendly explanation.
* Explanations (L2) are saved as drafts and an approval task goes to the doctor through the Orchestrator;
  the patient sees nothing until the doctor releases it. Text comes from the lab reference guidance (RAG)
  and the result's own reference range - no diagnosis."""
from __future__ import annotations

import json

from agents import rag
from agents.shared.base import create_agent_app
from agents.shared.llm import complete_json
from agents.shared.mcp_client import ToolError, call_tool
from common.auth import service_token
from common.db import Column, Database, DateTime, String, declarative_base, platform_tables, utcnow
from common.events import PoisonMessage
from common.http import ServiceClient
from common.logging import log

AGENT, SERVICE = "lab_results", "lab-results-agent"
Base = declarative_base()
_, ProcessedEvent, _, FailedWork = platform_tables(Base)


class Drafted(Base):
    __tablename__ = "drafted_orders"
    order_id = Column(String(16), primary_key=True)
    explanation_id = Column(String(16))
    at = Column(DateTime, default=utcnow)


db = Database(SERVICE)
Base.metadata.create_all(db.engine)
orchestrator = ServiceClient("orchestrator-agent", timeout=10.0)
SYSTEM = ("Write a short, calm, plain-language explanation of lab results for a patient using ONLY the guidance passages "
          "and reference ranges given. Do not diagnose, do not suggest treatment or doses. Say the doctor will discuss the "
          "results. Return JSON {text}.")
WORD = {"low": "lower than", "high": "higher than", "critical_low": "well below", "critical_high": "well above"}


def build_explanation(order: dict) -> tuple[str, list[str]]:
    parts, sources = [], []
    for r in order["results"]:
        g = rag.cite(f"LAB-{r['test']}")
        if g:
            sources.append(g["id"])
        rng = f"{r['ref'][0]:g}-{r['ref'][1]:g} {r['unit']}" if r.get("ref") and None not in r["ref"] else "the usual range"
        if r["flag"] == "normal":
            parts.append(f"{r['name']}: within the usual range ({rng}).")
        else:
            first = g["text"].split(". ")[0] + "." if g else ""
            parts.append(f"{r['name']}: {WORD.get(r['flag'], 'outside')} the usual range ({rng}). {first}")
    text = ("Here is a summary of your recent test results. " + " ".join(parts) +
            " Your doctor has reviewed these results and will talk with you about what they mean for you and any next steps.")
    return text, sources


def draft_and_request_approval(order_id: str, token: str, reason: str) -> dict | None:
    with db.session() as s:
        if s.get(Drafted, order_id):
            return None
    order = call_tool(AGENT, "get_order", {"order_id": order_id}, token)
    base_text, sources = build_explanation(order)
    out = complete_json(AGENT, SYSTEM, json.dumps({"results": [{k: r[k] for k in ("name", "flag", "ref", "unit")} for r in order["results"]],
                                                   "guidance": [rag.cite(f"LAB-{r['test']}") for r in order["results"]]}),
                        lambda: {"text": base_text})
    text = out.get("text") or base_text
    ex = call_tool(AGENT, "save_explanation_draft", {"order_id": order_id, "draft": text, "sources": sources}, token)
    with db.session() as s:
        s.merge(Drafted(order_id=order_id, explanation_id=ex["id"]))
    try:
        orchestrator.post("/v1/approvals", json={
            "agent": AGENT, "role": "doctor", "kind": "lab_explanation", "action": "release_explanation",
            "target_id": ex["id"], "patient_id": order["patient_id"], "assignee": order.get("doctor_id"),
            "title": f"Release result explanation for order {order_id} ({reason})", "preview": text, "sources": sources},
            token=token)
    except Exception as e:  # approval queue down: the draft stays in the Lab Service; failed work is retried
        log("approval.request_failed", "ERROR", error_code="DEP_UNAVAILABLE", exception=type(e).__name__)
        with db.session() as s:
            s.add(FailedWork(kind="approval_request", ref=ex["id"], error_code="DEP_UNAVAILABLE", payload={"order_id": order_id}))
    return {"explanation_id": ex["id"], "text": text, "sources": sources}


def on_critical(s, e):
    d = e["data"]
    if not d.get("alert_id") or not d.get("doctor_id"):
        raise PoisonMessage("critical event without alert_id/doctor_id")
    tok = service_token(AGENT)
    call_tool(AGENT, "notify_doctor", {"doctor_id": d["doctor_id"], "template": "critical_lab_value",
                                       "params": {"test": d["test"], "order_id": d["order_id"], "flag": d.get("flag", "critical")},
                                       "idempotency_key": f"critical:{d['alert_id']}"}, tok)
    call_tool(AGENT, "mark_critical_notified", {"alert_id": d["alert_id"]}, tok)
    log("lab.critical.paged", alert_id=d["alert_id"], patient_ref=e.get("patient_ref"))
    try:
        draft_and_request_approval(d["order_id"], tok, "critical value")
    except ToolError as exc:
        log("lab.explanation_deferred", "WARNING", error_code=exc.code)


def on_result(s, e):
    d = e["data"]
    if d.get("abnormal") and not d.get("critical"):
        try:
            draft_and_request_approval(d["order_id"], service_token(AGENT), "abnormal result")
        except ToolError as exc:
            log("lab.explanation_deferred", "WARNING", error_code=exc.code)


def handle(skill, inp, ctx):
    order_id = inp.get("order_id")
    if not order_id:
        return {"status": "error", "text": "order_id is required"}
    order = call_tool(AGENT, "get_order", {"order_id": order_id}, ctx.token)
    text, sources = build_explanation(order)
    abnormal = [r for r in order["results"] if r["flag"] != "normal"]
    return {"status": "ok", "order_id": order_id, "abnormal": [{"test": r["test"], "flag": r["flag"]} for r in abnormal],
            "draft_explanation": text, "sources": sources,
            "text": f"{len(abnormal)} of {len(order['results'])} results are outside the reference range."}


app = create_agent_app(AGENT, SERVICE, "Alerts doctors to critical values and drafts patient-friendly result explanations.",
                       [{"id": "explain_result", "name": "Explain result", "description": "order_id -> flags + draft explanation",
                         "tags": ["lab"]}],
                       handle, db=db, ProcessedEvent=ProcessedEvent, FailedWork=FailedWork,
                       consumers={"lab-events": {"CriticalLabValueDetected": on_critical, "LabResultReady": on_result}},
                       autonomy="L3 critical alert / L2 explanation")
