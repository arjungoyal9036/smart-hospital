# clinical-docs-agent

Drafts SOAP notes and discharge summaries grounded in EMR facts (every sentence cites a fact id).

| | |
|---|---|
| Owner | AI team |
| Local port | 8043 |
| Data owned | drafts |
| Entry point | `agents.clinical_docs.main:app` |
| Image | `agents/clinical_docs/Dockerfile` (build context: repository root) |
| API document | [docs/api/clinical-docs-agent.openapi.json](../../docs/api/clinical-docs-agent.openapi.json) |

**Notes:** L1: drafts need doctor approval before they reach the EMR.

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
uvicorn agents.clinical_docs.main:app --port 8043
curl localhost:8043/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
