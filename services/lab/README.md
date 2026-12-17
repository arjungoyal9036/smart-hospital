# lab-service

Lab orders, sample collection, result entry, reference ranges, critical-value detection and acknowledgement.

| | |
|---|---|
| Owner | Diagnostics team |
| Local port | 8006 |
| Data owned | lab orders, results, critical alerts |
| Entry point | `services.lab.app.main:app` |
| Image | `services/lab/Dockerfile` (build context: repository root) |
| API document | [docs/api/lab-service.openapi.json](../../docs/api/lab-service.openapi.json) |

**Notes:** Publishes CriticalLabValueDetected; acknowledgement time is an SLO.

## Events

- Publishes to `lab-events`: `CriticalLabValueDetected`, `LabResultReady`
- Subscribes to `emr-events`: `LabOrdered`

Delivery is at-least-once: outbox on publish, peek-lock + `processed_events` table on consume, dead-letter after 5 deliveries. Schemas: `events/schemas/`.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| GET | `/admin/failed-work` | Failed Work |
| POST | `/admin/critical-target` | Set Critical Target |
| GET | `/v1/lab/tests` | Catalogue |
| GET | `/v1/lab/reference/{code}` | Reference |
| GET | `/v1/lab/orders` | Orders |
| GET | `/v1/lab/orders/{oid}` | Get Order |
| POST | `/v1/lab/orders/{oid}/sample` | Sample |
| POST | `/v1/lab/orders/{oid}/results` | Enter Results |
| GET | `/v1/lab/results/{rid}` | Get Result |
| GET | `/v1/lab/patients/{pid}/results` | Patient Results |
| GET | `/v1/lab/critical` | Critical List |
| POST | `/v1/lab/critical/{aid}/notified` | Critical Notified |
| POST | `/v1/lab/critical/{aid}/ack` | Critical Ack |
| POST | `/v1/lab/orders/{oid}/explanation` | Save Explanation Draft |
| POST | `/v1/lab/explanations/{exid}/decision` | Release Explanation |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn services.lab.app.main:app --port 8006
curl localhost:8006/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
