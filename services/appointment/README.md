# appointment-service

Booking, rescheduling, cancellation, waitlist, check-in and walk-ins with double-booking protection.

| | |
|---|---|
| Owner | Front-desk team |
| Local port | 8004 |
| Data owned | appointments, waitlist |
| Entry point | `services.appointment.app.main:app` |
| Image | `services/appointment/Dockerfile` (build context: repository root) |
| API document | [docs/api/appointment-service.openapi.json](../../docs/api/appointment-service.openapi.json) |

**Notes:** Unique (doctor, slot) constraint + row lock: 20 parallel bookings -> exactly one 201.

## Events

- Publishes to `appointment-events`: `AppointmentBooked`, `AppointmentCancelled`, `AppointmentNoShow`, `AppointmentRescheduled`, `PatientCheckedIn`, `WaitlistSlotOffered`

Delivery is at-least-once: outbox on publish, peek-lock + `processed_events` table on consume, dead-letter after 5 deliveries. Schemas: `events/schemas/`.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| GET | `/admin/failed-work` | Failed Work |
| GET | `/v1/slots` | Free Slots |
| POST | `/v1/appointments` | Book |
| GET | `/v1/appointments` | List Appointments |
| GET | `/v1/appointments/{aid}` | Get Appointment |
| PUT | `/v1/appointments/{aid}` | Reschedule |
| POST | `/v1/appointments/{aid}/cancel` | Cancel |
| POST | `/v1/waitlist` | Join Waitlist |
| GET | `/v1/waitlist` | List Waitlist |
| POST | `/v1/appointments/{aid}/checkin` | Checkin |
| POST | `/v1/walkins` | Walk In |
| POST | `/v1/appointments/{aid}/start` | Start Consultation |
| POST | `/v1/appointments/{aid}/complete` | Complete |
| POST | `/v1/appointments/{aid}/noshow` | Noshow |
| GET | `/v1/stats/today` | Stats Today |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn services.appointment.app.main:app --port 8004
curl localhost:8004/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
