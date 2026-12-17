"""Base agent service: every agent runs as its own service with an A2A endpoint and agent card.

* GET  /.well-known/agent.json  - A2A agent card (name, description, url, skills, capabilities)
* POST /a2a                     - JSON-RPC 2.0 `message/send`; the message carries a data part
                                   {"skill": ..., "input": {...}}; the result is an A2A Task with a data artifact
* POST /admin/config            - runtime config (drill 3: wrong deployment name), SRE only

The wrapper adds what spec Phase 12 step 5 asks of a base agent class: telemetry (agent.run span and the
sh.agent.* metrics), output guardrails (no diagnostic language to patients), audit logging, and a
friendly failure response when the model or a tool is unavailable."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Callable

import httpx
from fastapi import Depends, Request
from fastapi.responses import JSONResponse

from agents.guardrails import AI_LABEL, SAFE_REDIRECT, check, diagnostic_language
from agents.shared.llm import RUNTIME, LLMError
from common import telemetry
from common.auth import Caller, caller_from_request, require_role, service_token
from common.config import url_for
from common.context import get_correlation_id
from common.errors import AppError
from common.logging import log
from common.service import create_service

FRIENDLY_FAILURE = ("Sorry, the assistant is temporarily unavailable. Your request was not lost - please try again in a "
                    "minute or contact the front desk. (Reference: {cid})")
PATIENT_FACING_SKILLS = {"chat", "faq", "explain_bill_patient"}


@dataclass
class Ctx:
    caller: Caller | None
    token: str | None
    agent: str
    skill: str

    @property
    def role(self):
        return getattr(self.caller, "role", None)


def create_agent_app(agent: str, service: str, description: str, skills: list[dict], handler: Callable,
                     consumers: dict | None = None, db=None, ProcessedEvent=None, FailedWork=None, background=None,
                     autonomy: str = "L1"):
    app = create_service(service, title=f"{agent} agent", description=description, db=db, ProcessedEvent=ProcessedEvent,
                         FailedWork=FailedWork, consumers=consumers, background=background)
    card = {"name": service, "description": description, "url": url_for(service) + "/a2a", "version": "1.0.0",
            "protocolVersion": "0.3.0", "capabilities": {"streaming": False, "pushNotifications": False},
            "defaultInputModes": ["application/json", "text/plain"], "defaultOutputModes": ["application/json"],
            "skills": skills, "x-autonomy": autonomy, "x-agent-key": agent}

    @app.get("/.well-known/agent.json", tags=["a2a"])
    @app.get("/.well-known/agent-card.json", tags=["a2a"], include_in_schema=False)
    def agent_card():
        return card

    @app.post("/a2a", tags=["a2a"])
    async def a2a(request: Request):
        body = await request.json()
        rid = body.get("id")
        try:
            caller = caller_from_request(request)
        except AppError as e:
            return JSONResponse({"jsonrpc": "2.0", "id": rid, "error": {"code": -32001, "message": e.message}}, status_code=200)
        if body.get("method") not in ("message/send", "tasks/send"):
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}}
        msg = (body.get("params") or {}).get("message") or {}
        data = next((p.get("data") for p in msg.get("parts", []) if p.get("kind") == "data"), {}) or {}
        text = " ".join(p.get("text", "") for p in msg.get("parts", []) if p.get("kind") == "text").strip()
        skill = data.get("skill") or "chat"
        inp = data.get("input") or {}
        if text and "text" not in inp:
            inp["text"] = text
        result = run_skill(agent, skill, inp, Ctx(caller, caller.token, agent, skill), handler)
        state = "failed" if result.get("status") == "failed" else (
            "input-required" if result.get("needs_input") else "completed")
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "kind": "task", "id": uuid.uuid4().hex, "contextId": inp.get("conversation_id") or get_correlation_id(),
            "status": {"state": state}, "artifacts": [{"artifactId": uuid.uuid4().hex, "parts": [{"kind": "data", "data": result}]}]}}

    @app.post("/admin/config", tags=["admin"])
    def admin_config(body: dict, c: Caller = Depends(require_role("sre", "administrator"))):
        if "chat_deployment" in body:
            RUNTIME["chat_deployment"] = str(body["chat_deployment"])
            log("config.changed", "WARNING", setting="chat_deployment", agent=agent)
        if "simulate_429_rate" in body:
            RUNTIME["simulate_429_rate"] = max(0.0, min(1.0, float(body["simulate_429_rate"])))
            log("config.changed", "WARNING", setting="simulate_429_rate", agent=agent)
        return {"runtime": RUNTIME}

    @app.get("/admin/config", tags=["admin"])
    def get_config(c: Caller = Depends(require_role("sre", "administrator"))):
        return {"runtime": RUNTIME}

    return app


def run_skill(agent: str, skill: str, inp: dict, ctx: Ctx, handler: Callable) -> dict:
    t0 = time.perf_counter()
    status = "ok"
    with telemetry.span("agent.run", agent=agent, intent=skill) as sp:
        try:
            result = handler(skill, inp, ctx) or {}
            if result.get("status") == "blocked":
                status = "blocked"
            # output guardrail: patient-facing text must not contain diagnostic or dosage language
            txt = result.get("text") or ""
            if (ctx.role == "patient" or skill in PATIENT_FACING_SKILLS) and txt and diagnostic_language(txt):
                check(agent, "output_diagnosis_filter", True)
                result = {**result, "text": SAFE_REDIRECT, "status": "blocked", "filtered": True}
                status = "blocked"
            else:
                check(agent, "output_diagnosis_filter", False)
            result.setdefault("ai_generated", True)
            result.setdefault("label", AI_LABEL)
            result.setdefault("status", status)
        except LLMError as e:
            status = "failed"
            telemetry.mark_error(sp, "LLM_ERROR")
            log("agent.failed", "ERROR", error_code="CONFIG_ERROR" if e.code == "404" else "LLM_RATE_LIMIT", agent=agent,
                intent=skill, code=e.code)
            result = {"status": "failed", "error_code": "LLM_UNAVAILABLE", "text": FRIENDLY_FAILURE.format(cid=get_correlation_id())}
        except AppError as e:
            status = "failed" if e.status >= 500 or e.code.startswith("DEP_") else "ok"
            if status == "failed":
                telemetry.mark_error(sp, e.code)
            log("agent.tool_error", "WARNING" if status == "ok" else "ERROR", error_code=e.code, agent=agent, intent=skill)
            result = {"status": "failed" if status == "failed" else "error", "error_code": e.code,
                      "text": e.message if status == "ok" else FRIENDLY_FAILURE.format(cid=get_correlation_id())}
        except Exception as e:
            status = "failed"
            telemetry.mark_error(sp, "INTERNAL_ERROR")
            sp.record_exception(e)
            log("agent.exception", "ERROR", error_code="INTERNAL_ERROR", agent=agent, intent=skill, exception=type(e).__name__)
            result = {"status": "failed", "error_code": "INTERNAL_ERROR", "text": FRIENDLY_FAILURE.format(cid=get_correlation_id())}
        sp.set_attribute("status", status)
    ms = (time.perf_counter() - t0) * 1000
    telemetry.counter("sh.agent.runs", agent=agent, status=status)
    telemetry.histogram("sh.agent.duration_ms", ms, agent=agent)
    log("agent.run", agent=agent, intent=skill, status=status, duration_ms=round(ms, 1))
    result["agent"] = agent
    result["duration_ms"] = round(ms, 1)
    return result


# ------------------------------------------------------------------------------------- A2A client
_http = httpx.Client(timeout=30.0)
_cards: dict[str, dict] = {}


def discover(component: str) -> dict:
    if component not in _cards:
        _cards[component] = _http.get(url_for(component) + "/.well-known/agent.json", timeout=3).json()
    return _cards[component]


def a2a_send(component: str, skill: str, data: dict, token: str | None = None, from_agent: str = "orchestrator") -> dict:
    """Delegate a task to another agent over A2A (JSON-RPC message/send) with trace context."""
    card = discover(component)
    with telemetry.span("a2a.send", target=component, skill=skill) as sp:
        headers = {"authorization": f"Bearer {token or service_token(from_agent)}", "x-correlation-id": get_correlation_id(),
                   "x-agent-name": from_agent}
        telemetry.inject_headers(headers)
        body = {"jsonrpc": "2.0", "id": uuid.uuid4().hex[:8], "method": "message/send",
                "params": {"message": {"role": "user", "messageId": uuid.uuid4().hex,
                                       "parts": [{"kind": "data", "data": {"skill": skill, "input": data}}]}}}
        try:
            r = _http.post(card["url"], json=body, headers=headers).json()
        except httpx.HTTPError:
            telemetry.mark_error(sp, "DEP_UNAVAILABLE")
            raise AppError("DEP_UNAVAILABLE", f"{component} unavailable", 503)
        if "error" in r:
            raise AppError("A2A_ERROR", r["error"].get("message", "agent error"), 502)
        task = r["result"]
        sp.set_attribute("state", task["status"]["state"])
        return task["artifacts"][0]["parts"][0]["data"]
