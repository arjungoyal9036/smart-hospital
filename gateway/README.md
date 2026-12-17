# gateway

Local stand-in for Azure API Management: routing `/api/<api>/...`, JWT validation, per-user throttling, correlation ids; also serves the web UI.

| | |
|---|---|
| Owner | Platform team |
| Local port | 8000 |
| Data owned | none |
| Entry point | `gateway.main:app` |
| Image | `gateway/Dockerfile` (build context: repository root) |
| API document | [docs/api/gateway.openapi.json](../docs/api/gateway.openapi.json) |

**Notes:** In Azure, APIM sits in front of it and applies the same policies (infra/apim). Incident response: `POST /admin/blocklist` blocks a client address (drill 4; APIM equivalent: `ip-filter`).

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| GET | `/admin/blocklist` | List Blocked |
| POST | `/admin/blocklist` | Block Source |
| DELETE | `/admin/blocklist/{source}` | Unblock Source |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn gateway.main:app --port 8000
curl localhost:8000/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
