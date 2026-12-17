# notification-service

Templated notifications (SMS/email/in-app simulated) with retry, failed-work store and redrive.

| | |
|---|---|
| Owner | Platform team |
| Local port | 8010 |
| Data owned | notifications, attempts, failed work |
| Entry point | `services.notification.app.main:app` |
| Image | `services/notification/Dockerfile` (build context: repository root) |
| API document | [docs/api/notification-service.openapi.json](../../docs/api/notification-service.openapi.json) |

**Notes:** Provider failure rate is adjustable for drill 4 (`POST /admin/provider`).

## Events

- Subscribes to `patient-events`: `PatientRegistered`
- Subscribes to `appointment-events`: `AppointmentBooked`, `AppointmentRescheduled`, `AppointmentCancelled`, `WaitlistSlotOffered`
- Subscribes to `lab-events`: `LabResultReady`, `CriticalLabValueDetected`
- Subscribes to `pharmacy-events`: `StockBelowReorderLevel`
- Subscribes to `bed-events`: `PatientAdmitted`, `PatientDischarged`
- Subscribes to `billing-events`: `InvoiceGenerated`, `PaymentReceived`

Delivery is at-least-once: outbox on publish, peek-lock + `processed_events` table on consume, dead-letter after 5 deliveries. Schemas: `events/schemas/`.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| GET | `/admin/failed-work` | Failed Work |
| POST | `/v1/notifications` | Create |
| GET | `/v1/notifications` | List |
| GET | `/v1/notifications/{nid}` | Get One |
| GET | `/v1/inbox` | Inbox |
| POST | `/admin/provider` | Provider Chaos |
| POST | `/admin/redrive/{fid}` | Redrive |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn services.notification.app.main:app --port 8010
curl localhost:8010/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
