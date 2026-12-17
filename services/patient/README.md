# patient-service

Patient registration, demographics, allergies, consent and the pseudonymous `patient_ref` used in all telemetry.

| | |
|---|---|
| Owner | Front-desk team |
| Local port | 8002 |
| Data owned | patients, allergies, consents |
| Entry point | `services.patient.app.main:app` |
| Image | `services/patient/Dockerfile` (build context: repository root) |
| API document | [docs/api/patient-service.openapi.json](../../docs/api/patient-service.openapi.json) |

**Notes:** Only clinical roles can change allergies; patients see only their own record.

## Events

- Publishes to `patient-events`: `PatientRegistered`

Delivery is at-least-once: outbox on publish, peek-lock + `processed_events` table on consume, dead-letter after 5 deliveries. Schemas: `events/schemas/`.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| GET | `/admin/failed-work` | Failed Work |
| POST | `/v1/patients` | Register |
| GET | `/v1/patients` | Search |
| GET | `/v1/patients/{pid}` | Get Patient |
| PUT | `/v1/patients/{pid}` | Update Patient |
| GET | `/v1/patients/{pid}/contact` | Get Contact |
| GET | `/v1/patients/{pid}/history` | Contact History |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn services.patient.app.main:app --port 8002
curl localhost:8002/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
