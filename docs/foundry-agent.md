# Billing and Insurance agent in Azure AI Foundry Agent Service (optional)

Status (17 Dec 2026): **the code path exists, but no Foundry project or agent has been created and the adapter has never run.**
This page describes what `agents/orchestrator/foundry_adapter.py` does and what has to be in place before it can be switched on.
The comparison with self-hosting is in [design-note.md](design-note.md), section 5.

## What the adapter does

- `enabled()` returns true only when both `FOUNDRY_PROJECT_ENDPOINT` and `FOUNDRY_AGENT_ID` are set. In Azure they come from the
  Bicep parameters `foundryProjectEndpoint` and `foundryAgentId`, which are empty by default, through the AI environment variables of the agent apps.
- In the orchestrator's `call_agent` node, a request routed to `billing-insurance-agent` (skills `precheck_claim` and `explain_bill`,
  from `/api/agents/chat` or `/api/agents/tasks/<intent>` through the gateway) goes to Foundry instead of the A2A call when the adapter is enabled.
- `run(skill, inp)` uses `azure.ai.agents.AgentsClient` with `DefaultAzureCredential` (the orchestrator's managed identity). It:
  1. creates a thread;
  2. posts one user message, the JSON `{"skill": ..., "input": {...}}` (the `token` field is removed);
  3. calls `runs.create_and_process` with `FOUNDRY_AGENT_ID`;
  4. takes the first assistant message, parses it as JSON (or wraps plain text as `{"text": ...}`), and returns it with `"hosted_in": "foundry"`.
- Telemetry: a `foundry.agent.run` span (agent, skill, run status) and `sh.agent.duration_ms{agent="billing_insurance_foundry"}`.
- What stays the same: the output guard, the approval step and the audit node run on the result as they do for the A2A agent.
  The agent registry (`GET /v1/agents`) lists `foundry:billing-insurance` with `up` = whether the adapter is enabled.

## What it does not do

- The **discharge chain** calls the self-hosted agent over A2A directly (`a2a_send`), so it never uses Foundry.
- There is no retry or fallback: an exception from the Foundry SDK is not caught in `call_agent`, whereas the A2A path retries once
  and returns a friendly error.
- The Foundry agent receives no user token.

## What the Foundry agent must provide (not done)

1. A Foundry project in the same region as the Azure OpenAI resource, and a deployment of the same model (gpt-5-mini).
2. An agent whose instructions match the self-hosted agent (`agents/billing_insurance/main.py`): explain bills only from the invoice
   lines with exact amounts; for claims, run the pre-check rules and explain each finding with its rule id. It must answer in the same
   JSON shape as the A2A agent, because the orchestrator reads `text`, `needs_approval` and `approval` (role `billing_officer`, action
   `submit_claim`, `target_id` = claim id).
3. Tool access to the billing tools (`get_invoice`, `get_charges`, `precheck_claim`, `list_invoices`). The MCP endpoint
   `mcp-servers /mcp/billing` is **internal** to the Container Apps environment and needs a bearer token and an `x-agent-name`
   header. A Foundry-hosted agent cannot reach it as deployed. It would need a reachable endpoint (for example through APIM with
   its own credential) and an identity on the allow-list.
4. A data-plane role on the Foundry project for the orchestrator's managed identity, so that `DefaultAzureCredential` can create threads and runs.
5. The two values set as Bicep parameters, then a new orchestrator revision.

Until all of this is in place and tested, leave both variables empty. The self-hosted agent is the supported path.
