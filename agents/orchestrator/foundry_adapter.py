"""Agent as a service: call the Billing and Insurance agent hosted in Azure AI Foundry Agent Service
(Phase 14 step 4). Enabled when FOUNDRY_PROJECT_ENDPOINT and FOUNDRY_AGENT_ID are set; otherwise the
Orchestrator uses the self-hosted A2A agent. The Foundry agent is created once (see
docs/foundry-agent.md) with the same instructions and the billing MCP server (mcp-servers /mcp/billing)
registered as its MCP tool; this adapter sends the task as a thread message and returns its JSON answer.
Comparison of the two hosting options is in docs/design-note.md."""
from __future__ import annotations

import json
import time

from common import telemetry
from common.config import env


def enabled() -> bool:
    return bool(env("FOUNDRY_PROJECT_ENDPOINT") and env("FOUNDRY_AGENT_ID"))


def run(skill: str, inp: dict) -> dict:  # pragma: no cover - requires Azure
    from azure.ai.agents import AgentsClient
    from azure.identity import DefaultAzureCredential

    t0 = time.perf_counter()
    with telemetry.span("foundry.agent.run", agent="billing_insurance", skill=skill) as sp:
        client = AgentsClient(endpoint=env("FOUNDRY_PROJECT_ENDPOINT"), credential=DefaultAzureCredential())
        thread = client.threads.create()
        client.messages.create(thread_id=thread.id, role="user",
                               content=json.dumps({"skill": skill, "input": {k: v for k, v in inp.items() if k != "token"}}))
        run_ = client.runs.create_and_process(thread_id=thread.id, agent_id=env("FOUNDRY_AGENT_ID"))
        sp.set_attribute("status", str(run_.status))
        msgs = list(client.messages.list(thread_id=thread.id))
        text = next((m.content[0].text.value for m in msgs if m.role == "assistant"), "{}")
        try:
            out = json.loads(text)
        except ValueError:
            out = {"text": text}
        telemetry.histogram("sh.agent.duration_ms", (time.perf_counter() - t0) * 1000, agent="billing_insurance_foundry")
        return {**out, "hosted_in": "foundry"}
