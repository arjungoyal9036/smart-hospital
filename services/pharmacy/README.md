# pharmacy-service

Prescription queue, safety-review attachment, dispensing and stock with reorder alerts.

| | |
|---|---|
| Owner | Pharmacy team |
| Local port | 8007 |
| Data owned | drugs, stock, dispenses, safety reviews |
| Entry point | `services.pharmacy.app.main:app` |
| Image | `services/pharmacy/Dockerfile` (build context: repository root) |
| API document | [docs/api/pharmacy-service.openapi.json](../../docs/api/pharmacy-service.openapi.json) |

**Notes:** Dispense is blocked until a pharmacist resolves agent warnings.

## Events

- Publishes to `pharmacy-events`: `MedicationDispensed`, `StockBelowReorderLevel`
- Subscribes to `emr-events`: `PrescriptionIssued`

Delivery is at-least-once: outbox on publish, peek-lock + `processed_events` table on consume, dead-letter after 5 deliveries. Schemas: `events/schemas/`.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| GET | `/admin/failed-work` | Failed Work |
| GET | `/v1/pharmacy/drugs` | Drugs |
| GET | `/v1/pharmacy/queue` | Queue |
| GET | `/v1/pharmacy/prescriptions/{rx}` | Get Rx |
| POST | `/v1/pharmacy/prescriptions/{rx}/safety-review` | Attach Review |
| POST | `/v1/pharmacy/prescriptions/{rx}/decision` | Decide |
| POST | `/v1/dispense` | Dispense |
| GET | `/v1/stock` | Stock |
| GET | `/v1/stock/alerts` | Stock Alerts |
| POST | `/v1/stock/{drug_id}/restock` | Restock |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn services.pharmacy.app.main:app --port 8007
curl localhost:8007/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
