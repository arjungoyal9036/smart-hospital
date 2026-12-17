# bed-ward-service

Wards, beds, admissions, transfers and discharge (saga participant).

| | |
|---|---|
| Owner | Clinical team |
| Local port | 8009 |
| Data owned | wards, beds, admissions |
| Entry point | `services.bed_ward.app.main:app` |
| Image | `services/bed_ward/Dockerfile` (build context: repository root) |
| API document | [docs/api/bed-ward-service.openapi.json](../../docs/api/bed-ward-service.openapi.json) |

**Notes:** Bed allocation is atomic; occupancy feeds the operations dashboard.

## Events

- Publishes to `bed-events`: `PatientAdmitted`, `PatientDischarged`

Delivery is at-least-once: outbox on publish, peek-lock + `processed_events` table on consume, dead-letter after 5 deliveries. Schemas: `events/schemas/`.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| GET | `/admin/failed-work` | Failed Work |
| GET | `/v1/wards` | Wards |
| GET | `/v1/occupancy` | Get Occupancy |
| POST | `/v1/admissions` | Admit |
| GET | `/v1/admissions` | Admissions |
| POST | `/v1/admissions/{aid}/transfer` | Transfer |
| POST | `/v1/admissions/{aid}/discharge` | Discharge |
| PUT | `/v1/beds/{bed_id}` | Set Bed |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn services.bed_ward.app.main:app --port 8009
curl localhost:8009/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
