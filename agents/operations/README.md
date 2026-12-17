# operations-agent

Daily operations brief: occupancy, waits, lab turnaround, stock, failures - every figure with its source query.

| | |
|---|---|
| Owner | AI team |
| Local port | 8047 |
| Data owned | rolling event windows |
| Entry point | `agents.operations.main:app` |
| Image | `agents/operations/Dockerfile` (build context: repository root) |
| API document | [docs/api/operations-agent.openapi.json](../../docs/api/operations-agent.openapi.json) |

**Notes:** L1: read-only.

## Events

- Subscribes to `appointment-events`: `AppointmentBooked`, `AppointmentCancelled`, `PatientCheckedIn`, `AppointmentNoShow`
- Subscribes to `pharmacy-events`: `StockBelowReorderLevel`
- Subscribes to `bed-events`: `PatientAdmitted`, `PatientDischarged`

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
uvicorn agents.operations.main:app --port 8047
curl localhost:8047/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
