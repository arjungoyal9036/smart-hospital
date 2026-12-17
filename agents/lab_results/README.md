# lab-results-agent

Pages the doctor on critical values; drafts plain-language result explanations for patients.

| | |
|---|---|
| Owner | AI team |
| Local port | 8044 |
| Data owned | explanation drafts |
| Entry point | `agents.lab_results.main:app` |
| Image | `agents/lab_results/Dockerfile` (build context: repository root) |
| API document | [docs/api/lab-results-agent.openapi.json](../../docs/api/lab-results-agent.openapi.json) |

**Notes:** L3 for the critical page (time-critical, idempotent); L1 for explanations (doctor releases).

## Events

- Subscribes to `lab-events`: `LabResultReady`, `CriticalLabValueDetected`

Delivery is at-least-once: outbox on publish, peek-lock + `processed_events` table on consume, dead-letter after 5 deliveries. Schemas: `events/schemas/`.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| GET | `/admin/failed-work` | Failed Work |
| GET | `/.well-known/agent.json` | Agent Card |
| POST | `/a2a` | A2A |
| GET | `/admin/config` | Get Config |
| POST | `/admin/config` | Admin Config |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn agents.lab_results.main:app --port 8044
curl localhost:8044/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
