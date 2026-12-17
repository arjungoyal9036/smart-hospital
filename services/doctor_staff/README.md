# doctor-staff-service

Departments, doctors, rosters and slot generation (working hours 07:00-21:00).

| | |
|---|---|
| Owner | Front-desk team |
| Local port | 8003 |
| Data owned | departments, doctors, schedules, slot holds |
| Entry point | `services.doctor_staff.app.main:app` |
| Image | `services/doctor_staff/Dockerfile` (build context: repository root) |
| API document | [docs/api/doctor-staff-service.openapi.json](../../docs/api/doctor-staff-service.openapi.json) |

**Notes:** Public read of departments (availability test).

## Events

- Subscribes to `appointment-events`: `AppointmentBooked`, `AppointmentRescheduled`, `AppointmentCancelled`

Delivery is at-least-once: outbox on publish, peek-lock + `processed_events` table on consume, dead-letter after 5 deliveries. Schemas: `events/schemas/`.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| GET | `/admin/failed-work` | Failed Work |
| GET | `/v1/departments` | Departments |
| GET | `/v1/doctors` | Doctors |
| GET | `/v1/doctors/{doctor_id}` | Doctor |
| GET | `/v1/doctors/{doctor_id}/slots` | Doctor Slots |
| GET | `/v1/slots` | Slots |
| POST | `/v1/slots` | Create Slots |
| POST | `/v1/slots/block` | Block Slot |
| PUT | `/v1/doctors/{doctor_id}/availability` | Weekly |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn services.doctor_staff.app.main:app --port 8003
curl localhost:8003/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
