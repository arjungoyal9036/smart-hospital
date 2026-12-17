"""MCP client: agents call service capabilities ONLY through MCP tools (JSON-RPC 2.0 `tools/call` on the
MCP server), with the end user's identity (bearer token) and the agent's name. Each call is a tool.call
span. The allow-list is checked here and again in the server (defence in depth)."""
from __future__ import annotations

import time
import uuid

import httpx

from agents.guardrails import TOOL_ALLOWLIST
from common import telemetry
from common.auth import service_token
from common.config import url_for
from common.context import get_correlation_id
from common.errors import AppError

SERVERS = {  # tool -> MCP server
    "search_slots": "appointment", "book_appointment": "appointment", "reschedule": "appointment", "cancel": "appointment",
    "list_my_appointments": "appointment", "get_waiting_times": "appointment", "join_waitlist": "appointment",
    "list_departments": "appointment",
    "get_patient_contact": "patient", "get_allergies": "patient",
    "get_encounter": "emr", "get_orders": "emr", "get_results": "emr", "get_summary_sources": "emr",
    "save_summary_draft": "emr", "get_vitals": "emr", "create_triage_note": "emr", "get_medications": "emr",
    "approve_summary": "emr",
    "get_result": "lab", "get_reference_range": "lab", "get_order": "lab", "save_explanation_draft": "lab",
    "mark_critical_notified": "lab", "release_explanation": "lab",
    "get_prescription": "pharmacy", "check_stock": "pharmacy", "attach_safety_review": "pharmacy", "list_drugs": "pharmacy",
    "get_stock_alerts": "pharmacy",
    "get_invoice": "billing", "get_charges": "billing", "precheck_claim": "billing", "list_invoices": "billing",
    "submit_claim": "billing", "generate_invoice": "billing",
    "notify_doctor": "notification", "notify_nurse": "notification", "send_patient_message": "notification",
    "query_metrics": "operations", "get_occupancy": "operations",
}
_client = httpx.Client(timeout=15.0)


class ToolError(AppError):
    pass


def call_tool(agent: str, tool: str, args: dict, token: str | None = None) -> dict | list:
    if tool not in TOOL_ALLOWLIST.get(agent, set()):
        telemetry.counter("sh.agent.guardrail_blocks", agent=agent, rule="tool_not_allowed")
        raise ToolError("GUARDRAIL_BLOCKED", f"tool {tool} not allowed for {agent}", 403)
    server = SERVERS[tool]
    t0 = time.perf_counter()
    with telemetry.span("tool.call", tool=tool, agent=agent, **{"mcp.server": server}) as sp:
        headers = {"authorization": f"Bearer {token or service_token(agent)}", "x-agent-name": agent,
                   "x-correlation-id": get_correlation_id()}
        telemetry.inject_headers(headers)
        body = {"jsonrpc": "2.0", "id": uuid.uuid4().hex[:8], "method": "tools/call",
                "params": {"name": tool, "arguments": args}}
        try:
            r = _client.post(f"{url_for('mcp-servers')}/mcp/{server}", json=body, headers=headers).json()
        except httpx.HTTPError:
            sp.set_attribute("status", "unavailable")
            telemetry.mark_error(sp, "DEP_UNAVAILABLE")
            raise ToolError("DEP_UNAVAILABLE", "tool server unavailable", 503)
        ms = (time.perf_counter() - t0) * 1000
        sp.set_attribute("duration_ms", round(ms, 1))
        telemetry.histogram("sh.agent.tool_ms", ms, tool=tool)
        if "error" in r:
            err = r["error"]
            data = err.get("data") or {}
            sp.set_attribute("status", "error")
            telemetry.mark_error(sp, data.get("code", "TOOL_ERROR"))
            raise ToolError(data.get("code", "TOOL_ERROR"), err.get("message", "tool failed"), data.get("status", 400))
        sp.set_attribute("status", "ok")
        res = r["result"]
        return res.get("structuredContent", res)


def list_tools(server: str) -> list[dict]:
    r = _client.post(f"{url_for('mcp-servers')}/mcp/{server}", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                     headers={"authorization": f"Bearer {service_token('orchestrator')}"}).json()
    return r["result"]["tools"]
