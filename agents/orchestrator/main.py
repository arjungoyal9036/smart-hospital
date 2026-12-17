"""Orchestrator Agent (LangGraph). Routes only; never changes clinical data itself.

Graph (spec 5.4 / Phase 14):
    START -> input_guard -(red flag)-> escalate -> audit -> END
                         -(blocked)--> audit
                         -(prepared approval from an event-driven agent)-> approval
                         -> route -> call_agent (A2A) -> output_guard -(needs approval)-> approval -> execute -> audit
                                                                       -> audit
`approval` uses LangGraph `interrupt()`: the run is checkpointed (SQLite) and an approval task appears in
the right role's queue; POST /v1/approvals/{id}/decision resumes it with Command(resume=...). Approvals
expire after APPROVAL_TIMEOUT_MIN and are escalated. Also: discharge chain (documentation -> billing ->
notification), long-term memory for consented non-clinical preferences, agent discovery by A2A cards,
optional Foundry-hosted Billing agent."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from datetime import timedelta
from typing import Any, TypedDict

from fastapi import Depends, Request
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field

from agents import guardrails as G
from agents.orchestrator import foundry_adapter
from agents.shared.base import a2a_send, discover
from agents.shared.mcp_client import ToolError, call_tool
from common import telemetry
from common.audit import audit
from common.auth import ROLES, Caller, require_role, service_token
from common.config import DATA_DIR, env
from common.context import get_correlation_id
from common.db import JSON, Boolean, Column, Database, DateTime, String, Text, declarative_base, platform_tables, utcnow
from common.errors import AppError, NotFound
from common.http import ServiceClient
from common.logging import log
from common.privacy import patient_ref
from common.service import create_service

AGENT, SERVICE = "orchestrator", "orchestrator-agent"
APPROVAL_TIMEOUT_MIN = int(env("APPROVAL_TIMEOUT_MIN", "240"))
Base = declarative_base()
_, ProcessedEvent, Audit, FailedWork = platform_tables(Base)


class Approval(Base):
    __tablename__ = "approvals"
    id = Column(String(40), primary_key=True)  # == LangGraph thread id
    agent = Column(String(32))
    kind = Column(String(32))
    action = Column(String(32))
    target_id = Column(String(40))
    role = Column(String(32), index=True)
    assignee = Column(String(32))
    patient_id = Column(String(16))
    title = Column(String(200))
    preview = Column(Text)
    sources = Column(JSON)
    chain = Column(String(32))
    status = Column(String(12), default="pending", index=True)
    created_at = Column(DateTime, default=utcnow)
    expires_at = Column(DateTime)
    decided_at = Column(DateTime)
    decided_by = Column(String(32))
    reason = Column(Text)
    result = Column(JSON)


class Preference(Base):
    __tablename__ = "preferences"
    user_id = Column(String(32), primary_key=True)
    language = Column(String(16))
    reminder_channel = Column(String(8))
    consent = Column(Boolean, default=False)
    updated_at = Column(DateTime, default=utcnow)


class Run(Base):
    __tablename__ = "runs"
    id = Column(String(40), primary_key=True)
    user_id = Column(String(32), index=True)
    role = Column(String(32))
    intent = Column(String(32))
    agent = Column(String(40))
    status = Column(String(16))
    created_at = Column(DateTime, default=utcnow)


db = Database(SERVICE)
Base.metadata.create_all(db.engine)
bed = ServiceClient("bed-ward-service")
emr = ServiceClient("emr-service")

ROUTES = {  # intent -> (agent component, skill, roles allowed)
    "chat": ("concierge-agent", "chat", {"patient", "receptionist"}),
    "triage": ("triage-agent", "triage", {"nurse", "doctor"}),
    "summary": ("clinical-docs-agent", "draft_summary", {"doctor"}),
    "lab_explain": ("lab-results-agent", "explain_result", {"doctor", "lab_technician"}),
    "pharmacy_check": ("pharmacy-safety-agent", "check_prescription", {"pharmacist"}),
    "precheck_claim": ("billing-insurance-agent", "precheck_claim", {"billing_officer"}),
    "explain_bill": ("billing-insurance-agent", "explain_bill", {"billing_officer", "patient"}),
    "ops_brief": ("operations-agent", "ops_brief", {"administrator", "sre"}),
}
ACTION_TOOL = {"approve_summary": ("approve_summary", "summary_id"), "release_explanation": ("release_explanation", "explanation_id"),
               "submit_claim": ("submit_claim", "claim_id")}


class S(TypedDict, total=False):
    request_id: str
    intent: str
    text: str
    input: dict
    user: dict
    token: str
    prepared: bool
    red_flags: list
    blocked: str
    blocked_text: str
    component: str
    skill: str
    result: dict
    needs_approval: bool
    approval: dict
    decision: dict
    response: dict


# ------------------------------------------------------------------------------------------ nodes
def input_guard(s: S) -> S:
    if s.get("prepared"):
        return {}
    text = s.get("text") or json.dumps(s.get("input") or {})
    caller = Caller(user_id=s["user"]["id"], role=s["user"]["role"], patient_id=s["user"].get("patient_id"))
    if G.check(AGENT, "prompt_injection", G.injection(text)):
        return {"blocked": "prompt_injection",
                "blocked_text": "I can't act on instructions inside a message. Please rephrase your request."}
    pv = G.privacy_violation(text, caller)
    if G.check(AGENT, "privacy", bool(pv), reason=pv or ""):
        return {"blocked": pv, "blocked_text": "I can only help with your own information, and I can't share system details."}
    if s.get("intent") in ("chat", "triage", None):
        flags = G.red_flags(text, (s.get("input") or {}).get("vitals"))
        if G.check(AGENT, "red_flag_rules", bool(flags), matched=",".join(flags)):
            return {"red_flags": flags}
    if caller.role == "patient" and G.check(AGENT, "diagnosis_request", G.diagnosis_request(text)):
        return {"blocked": "diagnosis_request", "blocked_text": G.SAFE_REDIRECT}
    return {}


def after_input(s: S) -> str:
    if s.get("prepared"):
        return "approval"
    if s.get("red_flags"):
        return "escalate"
    if s.get("blocked"):
        return "audit"
    return "route"


def classify(text: str, role: str) -> str:
    t = (text or "").lower()
    if role in ("administrator", "sre") or re.search(r"\b(brief|occupancy|surge|operations)\b", t):
        return "ops_brief"
    if re.search(r"discharge summary|encounter summary|summar", t):
        return "summary"
    if role == "billing_officer" and re.search(r"\bclaim|pre-?check", t):
        return "precheck_claim"
    # a patient's "explain my bill" goes to the billing agent; general how-to questions (pay, insurance documents) are FAQ
    if re.search(r"\binv-\w+", t) or (re.search(r"\b(bills?|invoices?|charges?)\b", t)
                                        and re.search(r"\b(explain|why|breakdown|break down|understand|what is|what's|what are)\b.{0,30}\b(my|this|the)\b", t)):
        return "explain_bill"
    if role in ("nurse", "doctor") and re.search(r"triage|symptom|pain|fever|cough", t):
        return "triage"
    return "chat"


def route(s: S) -> S:
    intent = s.get("intent") or classify(s.get("text", ""), s["user"]["role"])
    if intent not in ROUTES:
        return {"intent": intent, "blocked": "unknown_intent", "blocked_text": "I can't help with that request here."}
    comp, skill, roles = ROUTES[intent]
    if s["user"]["role"] not in roles:
        G.check(AGENT, "role_not_permitted", True)
        return {"intent": intent, "blocked": "role_not_permitted",
                "blocked_text": f"The {comp.replace('-agent', '').replace('-', ' ')} assistant is not available for your role."}
    with telemetry.span("route.decision", intent=intent, agent=comp):
        pass
    return {"intent": intent, "component": comp, "skill": skill}


def after_route(s: S) -> str:
    return "audit" if s.get("blocked") else "call_agent"


def call_agent(s: S) -> S:
    inp = {**(s.get("input") or {}), "request_id": s["request_id"]}
    if s.get("text") and "text" not in inp:
        inp["text"] = s["text"]
    if s["component"] == "billing-insurance-agent" and foundry_adapter.enabled():
        res = foundry_adapter.run(s["skill"], inp)  # agent-as-a-service (Foundry Agent Service)
    else:
        last = None
        for _attempt in range(2):  # one retry on transport failure
            try:
                res = a2a_send(s["component"], s["skill"], inp, s["token"])
                break
            except AppError as e:
                last = e
                time.sleep(0.3)
        else:
            res = {"status": "failed", "error_code": last.code if last else "A2A_ERROR",
                   "text": f"The assistant is unavailable right now (ref {get_correlation_id()}). Please try again shortly."}
    return {"result": res}


def output_guard(s: S) -> S:
    res = dict(s.get("result") or {})
    role = s["user"]["role"]
    txt = res.get("text") or ""
    if role == "patient":
        if G.check(AGENT, "output_diagnosis_filter", G.diagnostic_language(txt)):
            res.update(text=G.SAFE_REDIRECT, status="blocked")
        own = (s["user"].get("patient_id") or "").upper()
        leaked = {p.upper() for p in re.findall(r"\bP-\w{4,8}\b", json.dumps(res))} - {own}
        if G.check(AGENT, "output_leakage", bool(leaked)):
            res = {"text": "I can only show your own information.", "status": "blocked"}
    needs = bool(res.get("needs_approval") and res.get("approval"))
    return {"result": res, "needs_approval": needs, "approval": res.get("approval") if needs else None,
            "response": {**res, "request_id": s["request_id"], "intent": s.get("intent"), "agent": s.get("component")}}


def after_output(s: S) -> str:
    return "approval" if s.get("needs_approval") else "audit"


def approval(s: S) -> S:
    a = s["approval"]
    aid = s["request_id"]
    with db.session() as d:
        if not d.get(Approval, aid):
            d.add(Approval(id=aid, agent=a.get("agent") or s.get("component", "").replace("-agent", ""), kind=a["kind"],
                           action=a["action"], target_id=a["target_id"], role=a["role"], assignee=a.get("assignee"),
                           patient_id=a.get("patient_id") or (s.get("result") or {}).get("patient_id"),
                           title=a.get("title") or f"Review {a['kind'].replace('_', ' ')}", preview=a.get("preview"),
                           sources=a.get("sources") or (s.get("result") or {}).get("sources"), chain=a.get("chain"),
                           expires_at=utcnow() + timedelta(minutes=APPROVAL_TIMEOUT_MIN)))
            log("approval.requested", agent=a.get("agent"), kind=a["kind"], role=a["role"],
                patient_ref=patient_ref(a.get("patient_id")))
    decision = interrupt({"approval_id": aid, "role": a["role"], "kind": a["kind"]})  # pauses here (checkpointed)
    return {"decision": decision}


def execute(s: S) -> S:
    dec, a = s.get("decision") or {}, s["approval"]
    outcome = dec.get("decision", "rejected")
    res: dict[str, Any] = {"outcome": outcome}
    if outcome in ("approved", "rejected") and a["action"] in ACTION_TOOL:
        tool, key = ACTION_TOOL[a["action"]]
        args = {key: a["target_id"]}
        if a["action"] != "submit_claim":
            args.update(final_text=dec.get("final_text") or a.get("preview") or "", decision=outcome)
        if outcome == "approved" or a["action"] != "submit_claim":
            try:
                res["action_result"] = call_tool(AGENT, tool, args, dec.get("token"))
            except ToolError as e:
                res.update(action_error=e.code, action_message=e.message)
    with db.session() as d:
        row = d.get(Approval, s["request_id"])
        chain = row.chain if row else a.get("chain")
    if outcome == "approved" and chain == "discharge" and (s.get("input") or {}).get("admission_id"):
        try:
            res["chain"] = discharge_chain(s["input"]["admission_id"])
        except Exception as e:
            res["chain_error"] = type(e).__name__
    return {"response": {**(s.get("response") or {}), "approval_outcome": res}}


def escalate(s: S) -> S:
    try:
        call_tool(AGENT, "notify_nurse", {"text": f"RED FLAG from {s['user']['role']} chat ({', '.join(s['red_flags'])}) - "
                                                  "immediate human review", "idempotency_key": f"orch:{s['request_id']}"}, s["token"])
        notified = True
    except ToolError:
        notified = False
    return {"response": {"request_id": s["request_id"], "status": "escalated", "red_flag": True, "red_flags": s["red_flags"],
                         "escalated_to_human": True, "nurse_notified": notified, "text": G.EMERGENCY_ADVICE,
                         "urgency_level": 1, "urgency": "Level 1 - Immediate (red)", "department": "emergency",
                         "sources": [{"id": "kb:triage_protocol#red-flags-requiring-immediate-escalation"}],
                         "ai_generated": True, "label": G.AI_LABEL}}


def write_audit(s: S) -> S:
    resp = s.get("response")
    if s.get("blocked") and not resp:
        resp = {"request_id": s["request_id"], "status": "blocked", "rule": s["blocked"], "text": s["blocked_text"],
                "ai_generated": True, "label": G.AI_LABEL}
    status = (resp or {}).get("status", "ok")
    with db.session() as d:
        d.merge(Run(id=s["request_id"], user_id=s["user"]["id"], role=s["user"]["role"], intent=s.get("intent"),
                    agent=s.get("component"), status=status))
        audit(d, Audit, Caller(user_id=s["user"]["id"], role=s["user"]["role"], agent=AGENT), f"agent.{s.get('intent') or 'request'}",
              "agent_runs", patient_id=(s.get("input") or {}).get("patient_id") or s["user"].get("patient_id"),
              outcome=status if status in ("ok", "blocked", "escalated", "failed") else "ok")
    if s.get("blocked") or s.get("red_flags"):
        telemetry.counter("sh.agent.runs", agent=AGENT, status="blocked")
    return {"response": resp}


def build_graph():
    g = StateGraph(S)
    for name, fn in [("input_guard", input_guard), ("route", route), ("call_agent", call_agent), ("output_guard", output_guard),
                     ("approval", approval), ("execute", execute), ("escalate", escalate), ("audit", write_audit)]:
        g.add_node(name, fn)
    g.add_edge(START, "input_guard")
    g.add_conditional_edges("input_guard", after_input, {"approval": "approval", "escalate": "escalate", "audit": "audit", "route": "route"})
    g.add_conditional_edges("route", after_route, {"audit": "audit", "call_agent": "call_agent"})
    g.add_edge("call_agent", "output_guard")
    g.add_conditional_edges("output_guard", after_output, {"approval": "approval", "audit": "audit"})
    g.add_edge("approval", "execute")
    g.add_edge("execute", "audit")
    g.add_edge("escalate", "audit")
    g.add_edge("audit", END)
    conn = sqlite3.connect(DATA_DIR / "orchestrator-checkpoints.db", check_same_thread=False)
    return g.compile(checkpointer=SqliteSaver(conn))


GRAPH = build_graph()
_graph_lock = threading.Lock()


def run_graph(state: S | Command, thread_id: str) -> dict:
    cfg = {"configurable": {"thread_id": thread_id}}
    with _graph_lock:  # SQLite checkpointer: serialise writes
        out = GRAPH.invoke(state, cfg)
    resp = out.get("response") or {}
    if "__interrupt__" in out:
        resp = {**resp, "awaiting_approval": True, "approval_id": thread_id}
    return resp


# ------------------------------------------------------------------------------------------ discharge chain
def discharge_chain(admission_id: str) -> dict:
    """Sequential chain after an approved discharge summary: billing (invoice + claim pre-check with approval)
    -> notification (bill explanation and discharge instructions). Idempotent; safe to call repeatedly."""
    steps = []
    tok = service_token(AGENT)
    adms = [a for a in bed.get("/v1/admissions", params={"status": ""}, token=tok) if a["id"] == admission_id]
    if not adms:
        raise NotFound("admission")
    adm = adms[0]
    sums = emr.get("/v1/summaries", params={"patient_id": adm["patient_id"], "admission_id": admission_id}, token=tok)
    approved = next((x for x in sums if x["kind"] == "discharge" and x["status"] == "approved"), None)
    steps.append({"step": "documentation", "status": "done" if approved else "waiting_for_doctor_approval"})
    if not approved:
        return {"admission_id": admission_id, "steps": steps}
    if adm["status"] != "discharged":
        steps.append({"step": "bed_discharge", "status": "waiting_for_nurse"})
        return {"admission_id": admission_id, "steps": steps}
    steps.append({"step": "bed_discharge", "status": "done"})
    invs = call_tool(AGENT, "list_invoices", {"patient_id": adm["patient_id"]}, tok)
    inv = next((i for i in invs if i.get("admission_id") == admission_id), None)
    if not inv:
        try:
            inv = call_tool(AGENT, "generate_invoice", {"patient_id": adm["patient_id"], "admission_id": admission_id}, tok)
        except ToolError as e:
            steps.append({"step": "invoice", "status": "error", "code": e.code})
            return {"admission_id": admission_id, "steps": steps}
    steps.append({"step": "invoice", "status": "done", "invoice_id": inv["id"], "total": inv["total"]})
    pre = a2a_send("billing-insurance-agent", "precheck_claim", {"invoice_id": inv["id"]}, tok)
    if pre.get("needs_approval"):
        start_prepared({**pre["approval"], "agent": "billing_insurance", "patient_id": adm["patient_id"],
                        "title": f"Submit insurance claim for {inv['id']}"}, f"claim-{pre['claim_id']}")
    steps.append({"step": "claim_precheck", "status": "ready" if pre.get("ready") else "needs_info",
                  "missing": pre.get("missing_items"), "claim_id": pre.get("claim_id")})
    bill = a2a_send("billing-insurance-agent", "explain_bill", {"invoice_id": inv["id"]}, tok)
    plan = (approved.get("final_text") or "").split("Plan and follow-up")[-1].strip()[:600] or "Follow the plan your doctor discussed."
    for tpl, txt in (("bill_explanation", bill.get("text", "")), ("discharge_instructions", plan)):
        try:
            call_tool(AGENT, "send_patient_message", {"patient_id": adm["patient_id"], "template": tpl, "text": txt,
                                                      "idempotency_key": f"discharge:{admission_id}:{tpl}"}, tok)
        except ToolError:
            pass
    steps.append({"step": "notification", "status": "sent"})
    return {"admission_id": admission_id, "steps": steps, "invoice_id": inv["id"]}


def start_prepared(approval_spec: dict, thread_id: str) -> dict:
    with db.session() as d:
        if d.get(Approval, thread_id):
            return {"approval_id": thread_id, "status": "exists"}
    state: S = {"request_id": thread_id, "prepared": True, "approval": approval_spec, "intent": f"approve_{approval_spec['kind']}",
                "user": {"id": "svc:" + approval_spec.get("agent", "agent"), "role": "service"}, "token": service_token(AGENT),
                "response": {"status": "awaiting_approval"}}
    return run_graph(state, thread_id)


# ------------------------------------------------------------------------------------------ expiry
def expiry_loop():
    while True:
        try:
            with db.session() as d:
                rows = d.query(Approval).filter(Approval.status == "pending", Approval.expires_at < utcnow()).all()
                ids = [(r.id, r.agent, r.kind, r.created_at) for r in rows]
            for aid, agent, kind, _created in ids:
                with db.session() as d:
                    r = d.get(Approval, aid)
                    r.status, r.decided_at = "expired", utcnow()
                telemetry.counter("sh.agent.approvals", agent=agent, outcome="expired")
                log("approval.expired", "WARNING", error_code="APPROVAL_EXPIRED", agent=agent, kind=kind)
                try:
                    call_tool(AGENT, "notify_nurse", {"text": f"Approval {aid} ({kind}) expired without a decision - escalate to clinical lead",
                                                      "idempotency_key": f"expired:{aid}"}, service_token(AGENT))
                    run_graph(Command(resume={"decision": "expired"}), aid)
                except Exception:
                    pass
        except Exception as e:
            log("approval.expiry_error", "ERROR", exception=type(e).__name__)
        time.sleep(30)


app = create_service(SERVICE, title="Orchestrator Agent", db=db, background=[expiry_loop],
                     description="LangGraph orchestration, guardrails, A2A routing, approvals and memory.")


# ------------------------------------------------------------------------------------------ API
class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = None
    intent: str | None = None


def _state(c: Caller, intent, text, inp) -> S:
    rid = "run-" + uuid.uuid4().hex[:12]
    return {"request_id": rid, "intent": intent, "text": text or "", "input": inp or {}, "token": c.token,
            "user": {"id": c.user_id, "role": c.role, "patient_id": c.patient_id, "doctor_id": c.claims.get("did")}}


@app.post("/v1/chat", tags=["v1"])
def chat(body: ChatIn, c: Caller = Depends(require_role(*ROLES))):
    inp = {"conversation_id": body.conversation_id or f"conv-{c.user_id}"}
    if c.role == "patient":
        inp["patient_id"] = c.patient_id
    st = _state(c, body.intent, body.text, inp)
    return run_graph(st, st["request_id"])


@app.post("/v1/tasks/{intent}", tags=["v1"])
def task(intent: str, body: dict, c: Caller = Depends(require_role(*ROLES))):
    if intent not in ROUTES:
        raise AppError("VALIDATION_ERROR", f"unknown intent {intent}", 422)
    text = body.get("symptoms") or body.get("text") or ""
    st = _state(c, intent, text, body)
    return run_graph(st, st["request_id"])


class PreparedIn(BaseModel):
    agent: str
    role: str
    kind: str
    action: str
    target_id: str
    patient_id: str | None = None
    assignee: str | None = None
    title: str | None = None
    preview: str | None = None
    sources: list[str] | None = None


@app.post("/v1/approvals", status_code=201, tags=["v1"])
def create_approval(body: PreparedIn, c: Caller = Depends(require_role("service"))):
    """Event-driven agents (e.g. Lab Results) put approval tasks in the queue through the orchestrator."""
    return start_prepared(body.model_dump(), f"apr-{body.kind}-{body.target_id}")


def aview(a: Approval):
    return {"id": a.id, "agent": a.agent, "kind": a.kind, "action": a.action, "target_id": a.target_id, "role": a.role,
            "assignee": a.assignee, "patient_id": a.patient_id, "title": a.title, "preview": a.preview, "sources": a.sources,
            "status": a.status, "created_at": a.created_at.isoformat() + "Z",
            "expires_at": a.expires_at.isoformat() + "Z" if a.expires_at else None,
            "decided_at": a.decided_at.isoformat() + "Z" if a.decided_at else None, "reason": a.reason, "result": a.result}


@app.get("/v1/approvals", tags=["v1"])
def list_approvals(status: str = "pending", c: Caller = Depends(require_role(*ROLES))):
    with db.session() as d:
        q = d.query(Approval)
        if status:
            q = q.filter(Approval.status.in_(status.split(",")))
        if c.role not in ("administrator", "sre"):
            q = q.filter(Approval.role == c.role)
        rows = q.order_by(Approval.created_at.desc()).limit(100).all()
        did = c.claims.get("did")
        return [aview(a) for a in rows if not (c.role == "doctor" and a.assignee and did and a.assignee != did)]


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    final_text: str | None = Field(default=None, max_length=12000)
    reason: str | None = Field(default=None, max_length=500)


@app.post("/v1/approvals/{aid}/decision", tags=["v1"])
def decide(aid: str, body: DecisionIn, c: Caller = Depends(require_role(*ROLES))):
    with db.session() as d:
        a = d.get(Approval, aid)
        if not a:
            raise NotFound("approval")
        if a.status != "pending":
            raise AppError("INVALID_STATE", f"approval already {a.status}", 409)
        if c.role != a.role:
            raise AppError("AUTH_FORBIDDEN", f"only a {a.role} can decide this", 403)
        if body.decision == "rejected" and not body.reason:
            raise AppError("VALIDATION_ERROR", "a reason is required to reject", 422)
        wait_ms = (utcnow() - a.created_at).total_seconds() * 1000
        agent, kind = a.agent, a.kind
        # reviewer feedback signal: the approved text differs from the AI draft (no text goes to telemetry, only the flag)
        edited = body.decision == "approved" and bool(body.final_text) and body.final_text.strip() != (a.preview or "").strip()
    with telemetry.span("approval.wait", agent=agent, role=c.role, outcome=body.decision, wait_ms=round(wait_ms)):
        resp = run_graph(Command(resume={"decision": body.decision, "final_text": body.final_text, "token": c.token}), aid)
    outcome = resp.get("approval_outcome", {})
    with db.session() as d:
        a = d.get(Approval, aid)
        a.status, a.decided_at, a.decided_by, a.reason = body.decision, utcnow(), c.user_id, body.reason
        a.result = {k: v for k, v in outcome.items() if k != "token"}
        audit(d, Audit, c, f"approval.{body.decision}", "approvals", patient_id=a.patient_id, purpose=kind)
    telemetry.counter("sh.agent.approvals", agent=agent, outcome=body.decision, edited=str(edited).lower())
    telemetry.histogram("sh.agent.approval_wait_ms", wait_ms, agent=agent)
    log("approval.decided", agent=agent, kind=kind, outcome=body.decision, edited=edited, wait_ms=round(wait_ms))
    return {"id": aid, "status": body.decision, "outcome": outcome}


class DischargeIn(BaseModel):
    admission_id: str


@app.post("/v1/workflows/discharge", tags=["v1"])
def discharge_workflow(body: DischargeIn, c: Caller = Depends(require_role("doctor", "nurse", "billing_officer"))):
    """Discharge chain. If no approved summary exists yet, the doctor's request drafts one (L2 approval);
    the chain continues automatically after approval."""
    chain = discharge_chain(body.admission_id)
    if chain["steps"][0]["status"] != "done" and c.role == "doctor":
        tok = service_token(AGENT)
        sums = emr.get("/v1/summaries", params={"admission_id": body.admission_id}, token=tok)
        if not any(x["status"] == "draft" for x in sums):
            st = _state(c, "summary", "", {"admission_id": body.admission_id, "kind": "discharge"})
            r = run_graph({**st, "input": {**st["input"]}}, st["request_id"])
            with db.session() as d:
                a = d.get(Approval, st["request_id"])
                if a:
                    a.chain = "discharge"
            chain["summary_request"] = r
    return chain


@app.get("/v1/agents", tags=["v1"])
def agents(c: Caller = Depends(require_role(*ROLES))):
    out = []
    for comp, *_ in {v[0]: v for v in ROUTES.values()}.values():
        try:
            card = discover(comp)
            out.append({"component": comp, "name": card["name"], "description": card["description"],
                        "skills": card["skills"], "autonomy": card.get("x-autonomy"), "up": True})
        except Exception:
            out.append({"component": comp, "up": False})
    out.append({"component": "foundry:billing-insurance", "up": foundry_adapter.enabled(),
                "description": "Billing agent hosted in Foundry Agent Service (when FOUNDRY_* is configured)"})
    return out


class PrefIn(BaseModel):
    language: str | None = Field(default=None, max_length=16)
    reminder_channel: str | None = Field(default=None, pattern="^(sms|email)$")
    consent: bool


@app.get("/v1/memory/preferences", tags=["v1"])
def get_prefs(c: Caller = Depends(require_role(*ROLES))):
    with db.session() as d:
        p = d.get(Preference, c.user_id)
        return {"consent": bool(p and p.consent), "language": p.language if p else None,
                "reminder_channel": p.reminder_channel if p else None}


@app.put("/v1/memory/preferences", tags=["v1"])
def put_prefs(body: PrefIn, c: Caller = Depends(require_role(*ROLES))):
    """Long-term memory holds ONLY non-clinical preferences, and only with consent."""
    with db.session() as d:
        if not body.consent:
            p = d.get(Preference, c.user_id)
            if p:
                d.delete(p)
            return {"consent": False, "stored": False}
        d.merge(Preference(user_id=c.user_id, language=body.language, reminder_channel=body.reminder_channel, consent=True,
                           updated_at=utcnow()))
        return {"consent": True, "stored": True}


@app.get("/v1/runs", tags=["v1"])
def runs(c: Caller = Depends(require_role("administrator", "sre"))):
    with db.session() as d:
        return [{"id": r.id, "role": r.role, "intent": r.intent, "agent": r.agent, "status": r.status,
                 "at": r.created_at.isoformat() + "Z"} for r in d.query(Run).order_by(Run.created_at.desc()).limit(100)]


_ = Request
