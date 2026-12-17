# emr-service

Encounters, vitals, diagnoses, notes, prescriptions, lab orders and discharge summaries (approved drafts only).

| | |
|---|---|
| Owner | Clinical team |
| Local port | 8005 |
| Data owned | encounters, vitals, notes, prescriptions, summaries |
| Entry point | `services.emr.app.main:app` |
| Image | `services/emr/Dockerfile` (build context: repository root) |
| API document | [docs/api/emr-service.openapi.json](../../docs/api/emr-service.openapi.json) |

**Notes:** Drafts from agents are stored as drafts until a doctor approves.

## Events

- Publishes to `emr-events`: `EncounterClosed`, `LabOrdered`, `PrescriptionIssued`
- Subscribes to `patient-events`: `PatientRegistered`
- Subscribes to `appointment-events`: `PatientCheckedIn`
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
| POST | `/v1/encounters` | Open Encounter |
| GET | `/v1/encounters` | List Encounters |
| GET | `/v1/encounters/{eid}` | Get Encounter |
| POST | `/v1/encounters/{eid}/triage` | Save Triage |
| POST | `/v1/encounters/{eid}/vitals` | Add Vitals |
| GET | `/v1/patients/{pid}/vitals/latest` | Latest Vitals |
| POST | `/v1/encounters/{eid}/notes` | Add Note |
| PUT | `/v1/notes/{note_id}` | Amend Note |
| GET | `/v1/notes/{note_id}/history` | Note History |
| PUT | `/v1/encounters/{eid}/diagnosis` | Set Diagnosis |
| POST | `/v1/encounters/{eid}/orders` | Order Tests |
| POST | `/v1/prescriptions` | Prescribe |
| GET | `/v1/prescriptions/{rx_id}` | Get Prescription |
| POST | `/v1/encounters/{eid}/close` | Close Encounter |
| GET | `/v1/summary-sources` | Summary Sources |
| POST | `/v1/summaries/draft` | Save Summary Draft |
| POST | `/v1/summaries/{sid}/decision` | Decide Summary |
| GET | `/v1/summaries` | List Summaries |
| GET | `/v1/patients/{pid}/record` | Patient Record |
| GET | `/v1/patients/{pid}/medications` | Current Medications |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn services.emr.app.main:app --port 8005
curl localhost:8005/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
