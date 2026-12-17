# pharmacy-safety-agent

Checks new prescriptions for interactions, allergies, dose limits and stock; attaches a cited review.

| | |
|---|---|
| Owner | AI team |
| Local port | 8045 |
| Data owned | reviews |
| Entry point | `agents.pharmacy_safety.main:app` |
| Image | `agents/pharmacy_safety/Dockerfile` (build context: repository root) |
| API document | [docs/api/pharmacy-safety-agent.openapi.json](../../docs/api/pharmacy-safety-agent.openapi.json) |

**Notes:** L1: warnings only; the pharmacist decides.

## Events

- Subscribes to `emr-events`: `PrescriptionIssued`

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
uvicorn agents.pharmacy_safety.main:app --port 8045
curl localhost:8045/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
