# triage-agent

Symptom intake: urgency level 1-5, department suggestion, red-flag escalation to a nurse, protocol citations.

| | |
|---|---|
| Owner | AI team |
| Local port | 8042 |
| Data owned | triage runs |
| Entry point | `agents.triage.main:app` |
| Image | `agents/triage/Dockerfile` (build context: repository root) |
| API document | [docs/api/triage-agent.openapi.json](../../docs/api/triage-agent.openapi.json) |

**Notes:** L1: advice to staff only; never diagnoses.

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
uvicorn agents.triage.main:app --port 8042
curl localhost:8042/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
