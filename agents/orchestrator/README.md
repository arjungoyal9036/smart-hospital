# orchestrator-agent

LangGraph supervisor: guards input, routes to a specialist over A2A, guards output, pauses for human approval, executes and audits. Runs the discharge workflow.

| | |
|---|---|
| Owner | AI team |
| Local port | 8040 |
| Data owned | approvals, preferences, runs, graph checkpoints |
| Entry point | `agents.orchestrator.main:app` |
| Image | `agents/orchestrator/Dockerfile` (build context: repository root) |
| API document | [docs/api/orchestrator-agent.openapi.json](../../docs/api/orchestrator-agent.openapi.json) |

**Notes:** L1-L3 routing; approvals expire after 24 h into failed work.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| POST | `/v1/chat` | Chat |
| POST | `/v1/tasks/{intent}` | Task |
| POST | `/v1/approvals` | Create Approval |
| GET | `/v1/approvals` | List Approvals |
| POST | `/v1/approvals/{aid}/decision` | Decide |
| POST | `/v1/workflows/discharge` | Discharge Workflow |
| GET | `/v1/agents` | Agents |
| GET | `/v1/memory/preferences` | Get Prefs |
| PUT | `/v1/memory/preferences` | Put Prefs |
| GET | `/v1/runs` | Runs |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn agents.orchestrator.main:app --port 8040
curl localhost:8040/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
