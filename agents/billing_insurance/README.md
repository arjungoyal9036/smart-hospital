# billing-insurance-agent

Explains bills in plain language (reconciled to the invoice) and pre-checks insurance claims.

| | |
|---|---|
| Owner | AI team |
| Local port | 8046 |
| Data owned | claim prechecks |
| Entry point | `agents.billing_insurance.main:app` |
| Image | `agents/billing_insurance/Dockerfile` (build context: repository root) |
| API document | [docs/api/billing-insurance-agent.openapi.json](../../docs/api/billing-insurance-agent.openapi.json) |

**Notes:** L2: claim submission needs a billing officer's approval.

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
uvicorn agents.billing_insurance.main:app --port 8046
curl localhost:8046/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
