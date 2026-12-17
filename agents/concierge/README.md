# concierge-agent

Patient assistant: booking/rescheduling/cancelling (after explicit confirmation), FAQ from the knowledge base, reminders.

| | |
|---|---|
| Owner | AI team |
| Local port | 8041 |
| Data owned | conversations |
| Entry point | `agents.concierge.main:app` |
| Image | `agents/concierge/Dockerfile` (build context: repository root) |
| API document | [docs/api/concierge-agent.openapi.json](../../docs/api/concierge-agent.openapi.json) |

**Notes:** L2: acts only after the patient says yes.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| GET | `/.well-known/agent.json` | Agent Card |
| POST | `/a2a` | A2A |
| GET | `/admin/config` | Get Config |
| POST | `/admin/config` | Admin Config |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn agents.concierge.main:app --port 8041
curl localhost:8041/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
