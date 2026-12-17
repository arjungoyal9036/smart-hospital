# billing-service

Charges, invoices, discounts, payments, PDF invoices and insurance claims.

| | |
|---|---|
| Owner | Finance team |
| Local port | 8008 |
| Data owned | charges, invoices, payments, claims |
| Entry point | `services.billing.app.main:app` |
| Image | `services/billing/Dockerfile` (build context: repository root) |
| API document | [docs/api/billing-service.openapi.json](../../docs/api/billing-service.openapi.json) |

**Notes:** Claim submission needs a billing officer's approval.

## Events

- Publishes to `billing-events`: `InvoiceGenerated`, `PaymentReceived`
- Subscribes to `patient-events`: `PatientRegistered`
- Subscribes to `emr-events`: `EncounterClosed`
- Subscribes to `lab-events`: `LabResultReady`
- Subscribes to `pharmacy-events`: `MedicationDispensed`
- Subscribes to `bed-events`: `PatientAdmitted`, `PatientDischarged`

Delivery is at-least-once: outbox on publish, peek-lock + `processed_events` table on consume, dead-letter after 5 deliveries. Schemas: `events/schemas/`.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| GET | `/admin/failed-work` | Failed Work |
| GET | `/v1/charges` | Charges |
| POST | `/v1/invoices` | Generate Invoice |
| GET | `/v1/invoices` | List Invoices |
| GET | `/v1/invoices/{iid}` | Get Invoice |
| GET | `/v1/invoices/{iid}/pdf` | Invoice Pdf |
| POST | `/v1/invoices/{iid}/payments` | Pay |
| POST | `/v1/claims/precheck` | Precheck |
| POST | `/v1/claims/{cid}/submit` | Submit Claim |
| GET | `/v1/claims` | List Claims |
| POST | `/v1/mock-insurer/claims` | Mock Insurer |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn services.billing.app.main:app --port 8008
curl localhost:8008/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
