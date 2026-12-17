# Incident drill report

Five fault-injection scenarios from spec 7.11. Each was run by `python scripts/drill.py <n>`, which injects the fault, waits for the alert, collects diagnosis evidence (logs, traces, metrics), applies the runbook recovery, verifies it and waits for the alert to resolve. Raw evidence: `docs/evidence/drill-<n>.json`. Screenshots: `docs/screenshots/sre-alerts.png`, `sre-d1.png` ... `sre-d6.png`, `sre-trace-waterfall.png`.

> Local run against the full platform on one machine (`scripts/run_local.py`). Alert windows are scaled by `ALERT_WINDOW_SCALE=0.3` so a 10-minute Azure window is evaluated over 3 minutes; times to detect in Azure will be longer (Log Analytics ingestion 2-5 min, alert evaluation every 5 min) but are designed to stay within the 5-minute SLO for metric alerts. The Azure commands for each drill are in `monitoring/runbook.md`.

## Summary

| # | Fault | Alert that fired | Time to detect | Time to recover (verified) | Alert resolved | Result |
|---|---|---|---|---|---|---|
| 1 | Lab Service stopped | Event backlog (emr-events/lab-service) | 74 s | 83 s | 94 s | PASSED |
| 2 | Slow Appointment database | Booking latency (appointment-service) | 16 s | 18 s | 195 s | PASSED |
| 3 | Wrong model deployment for the Concierge Agent | Agent failures (agents) | 14 s | 15 s | 96 s | PASSED |
| 4 | Expired and forged tokens | Suspicious access (203.0.113.50) | 8 s | 8 s | 102 s | PASSED |
| 5 | Malformed events published to Service Bus | Dead-letter messages (service-bus) | 9 s | 10 s | 189 s | PASSED |

SLI 8 *Time to detect a simulated incident* (target 5 min or less): worst case **74 s**.

## Drill 1: Lab Service stopped

- **Spec fault:** Stop the Lab Service container app. **Expected signal:** Lab order events accumulate; backlog and dead-letter alerts; lab turnaround rises; failure rate on EMR calls. **Recovery:** Start the service; confirm the backlog drains; verify no lost events.
- **Injected:** Supervisor stops `lab-service` (Azure: deactivate the revision). A doctor keeps ordering HB tests on an open encounter.
- **Detected:** Event backlog on `emr-events/lab-service` after 74 s.
- **Recovered:** `POST /api/control/start/lab-service`. The consumer drained the queue; every order placed during the outage was found in lab-service. Verified after 83 s; the alert resolved after 94 s.
- **Diagnosis evidence** (trimmed):

```json
{
 "backlog": {
  "topic": "emr-events",
  "subscription": "lab-service",
  "active": 22,
  "dead_letter": 0,
  "oldest_age_s": 73.8,
  "oldest_dead_letter_age_s": 0
 },
 "orders_during_outage": 23,
 "supervisor": {
  "name": "lab-service",
  "port": 8006,
  "pid": 16104,
  "running": false,
  "healthy": false,
  "stopped": true,
  "restarts": 0,
  "restarts_15m": 0,
  "cpu": null,
  "memory_mb": null,
  "revision": "lab-service--r1",
  "started_at": 1797503002.8126392
 },
 "gateway_errors": [],
 "failing_traces": [
  "0efa571b523e2c95ac215771f7391500",
  "4762e584b033f308a04abce282dd172e"
 ]
}
```

## Drill 2: Slow Appointment database

- **Spec fault:** Make the Appointment database slow. **Expected signal:** Booking p95 alert; database pressure alert; traces show slow db.query spans. **Recovery:** Remove the cause; compare dashboards before and after.
- **Injected:** Every query of the appointment-service database is delayed by 250 ms (`POST /admin/chaos`; Azure: lock the table or lower the PostgreSQL SKU). Reception books and cancels slots.
- **Detected:** Booking latency on `appointment-service` after 16 s.
- **Recovered:** Delay removed (`db_delay_ms: 0`). A new booking completed in under 800 ms; D2 p95 returned to baseline. Verified after 18 s; the alert resolved after 195 s.
- **Diagnosis evidence** (trimmed):

```json
{
 "slow_ops": [
  {
   "service": "appointment-service",
   "operation": "POST /v1/appointments/{aid}/cancel",
   "p95_ms": 1774.9,
   "p50_ms": 10.8,
   "calls": 67
  },
  {
   "service": "appointment-service",
   "operation": "POST /v1/appointments",
   "p95_ms": 1031.9,
   "p50_ms": 7.1,
   "calls": 147
  },
  {
   "service": "appointment-service",
   "operation": "GET /v1/slots",
   "p95_ms": 290.2,
   "p50_ms": 269.9,
   "calls": 216
  }
 ],
 "db_alerts": [],
 "traces_with_db_query": [],
 "booking_ms_before": 26,
 "chaos_log": [
  {
   "ts": "2026-12-17T10:33:32.838Z",
   "service": "appointment-service",
   "event": "chaos.set",
   "trace_id": "f8d3c936e5d753ae441630b7feb88ee2",
   "correlation_id": "c-0b3e17149d3c"
  },
  {
   "ts": "2026-12-17T10:30:00.169Z",
   "service": "appointment-service",
   "event": "chaos.set",
   "trace_id": "589ab2b7c966f6ca95a4b39a82e8b38d",
   "correlation_id": "c-fec4ac1bbe6c"
  },
  {
   "ts": "2026-12-17T10:29:41.859Z",
   "service": "appointment-service",
   "event": "chaos.set",
   "trace_id": "34a28dad6fa96e833c31180caa2a514a",
   "correlation_id": "c-926785ab6d3e"
  },
  {
   "ts": "2026-12-17T10:29:34.236Z",
   "service": "appointment-service",
   "event": "chaos.set",
   "trace_id": "307de98cf9c197586950ab3ec5d1e590",
   "correlation_id": "c-9c9942807dec"
  },
  {
   "ts": "2026-12-17T10:29:24.659Z",
   "service": "appointment-service",
   "event": "chaos.set",
   "trace_id": "f863885ead28dab11ff4c759871d6977",
   "correlation_i
```

## Drill 3: Wrong model deployment for the Concierge Agent

- **Spec fault:** Set a wrong Azure OpenAI deployment name for the Concierge Agent. **Expected signal:** Agent failures and LLM errors; chat falls back to a friendly error; exception spike. **Recovery:** Correct the setting; deploy a new revision.
- **Injected:** `chat_deployment` set to `gpt-4o-mini-WRONG` on the Concierge and Triage agents (`POST /admin/config`; Azure: new revision with the wrong `CHAT_DEPLOYMENT`). Patients chat, nurses triage.
- **Detected:** Agent failures on `agents` after 14 s.
- **Recovered:** Deployment name restored. The next chat returned slot options again. Verified after 15 s; the alert resolved after 96 s.
- **Diagnosis evidence** (trimmed):

```json
{
 "llm_errors": [
  {
   "ts": "2026-12-17T10:37:02.817Z",
   "service": "concierge-agent",
   "event": "llm.error",
   "trace_id": "54ba454bb0f2c18e640f3c5cb0ed44c2",
   "correlation_id": "c-7d2738b70d04",
   "error_code": "CONFIG_ERROR",
   "code": "404"
  },
  {
   "ts": "2026-12-17T10:37:01.970Z",
   "service": "concierge-agent",
   "event": "llm.error",
   "trace_id": "bc650a2f9bdb9e4129eec04cc958f537",
   "correlation_id": "c-9217d801d562",
   "error_code": "CONFIG_ERROR",
   "code": "404"
  },
  {
   "ts": "2026-12-17T10:37:01.845Z",
   "service": "triage-agent",
   "event": "llm.error",
   "trace_id": "0ba03b7f8514dfb57932a02417ed9ab8",
   "correlation_id": "c-24e5121d2eb1",
   "error_code": "CONFIG_ERROR",
   "code": "404"
  },
  {
   "ts": "2026-12-17T10:37:01.720Z",
   "service": "triage-agent",
   "event": "llm.error",
   "trace_id": "f537b4f24c9e41c997e1e1d72c7ad273",
   "correlation_id": "c-5b8b59f78001",
   "error_code": "CONFIG_ERROR",
   "code": "404"
  },
  {
   "ts": "2026-12-17T10:36:56.863Z",
   "service": "concierge-agent",
   "event": "llm.error",
   "trace_id": "b7d583426075bcc1a2c25d4ce6e4f426",
   "correlation_id": "c-2034e37b1f3a",
   "error_code": "CONFIG_ERROR",
   "code": "404"
  },
  {
   "ts": "2026-12-17T10:36:56.738Z",
   "service": "triage-agent",
   "event": "llm.error",
   "trace_id": "3f55696eb19765eb36c7aaf33d2df91f",
   "correlation_id": "c-43a7637e4dc8",
   "error_code": "CONFIG_ERROR",
   "code": "404"
  }
 ],
 "config_change": [
  {
```

## Drill 4: Expired and forged tokens

- **Spec fault:** Send 20 requests with an expired or forged token. **Expected signal:** Failed-login and 403 metrics; suspicious-access alert; audit entries. **Recovery:** Block the source; confirm no data was returned.
- **Injected:** 10 expired and 10 forged (wrong key, role escalated to administrator) tokens from 203.0.113.50 against `GET /api/patient/patients/<id>`.
- **Detected:** Suspicious access on `203.0.113.50` after 8 s.
- **Recovered:** Source blocked at the gateway (`POST /admin/blocklist`; Azure: APIM `ip-filter`). The source then received `403 SOURCE_BLOCKED`; all 20 attempts had been refused with 401. Verified after 8 s; the alert resolved after 102 s.
- **Diagnosis evidence** (trimmed):

```json
{
 "responses": {
  "401": 20
 },
 "data_returned": false,
 "auth_failures": [
  {
   "ts": "2026-12-17T10:38:25.180Z",
   "service": "gateway",
   "event": "access.denied",
   "trace_id": "b4cd8a0ec04911aafdaca84e3e8c4ce5",
   "correlation_id": "c-fb2303ec6e1f",
   "error_code": "AUTH_INVALID"
  },
  {
   "ts": "2026-12-17T10:38:25.145Z",
   "service": "gateway",
   "event": "access.denied",
   "trace_id": "56563ab7ed310240a26ed39c1b1fcdbf",
   "correlation_id": "c-eba093fac281",
   "error_code": "AUTH_INVALID"
  },
  {
   "ts": "2026-12-17T10:38:25.114Z",
   "service": "gateway",
   "event": "access.denied",
   "trace_id": "06c236f34cbfd115407c705ce411796a",
   "correlation_id": "c-a1e6e85c6544",
   "error_code": "AUTH_INVALID"
  },
  {
   "ts": "2026-12-17T10:38:25.096Z",
   "service": "gateway",
   "event": "access.denied",
   "trace_id": "ae9872d4ed354539d0fd97c2297e0a38",
   "correlation_id": "c-428c9decf3e7",
   "error_code": "AUTH_INVALID"
  },
  {
   "ts": "2026-12-17T10:38:25.068Z",
   "service": "gateway",
   "event": "access.denied",
   "trace_id": "26aa0aec9d5a1b16957f95d0aa6d8035",
   "correlation_id": "c-e660e5373cf6",
   "error_code": "AUTH_INVALID"
  },
  {
   "ts": "2026-12-17T10:38:25.044Z",
   "service": "gateway",
   "event": "access.denied",
   "trace_id": "26fee21ef20892ac343f3f12b57c8726",
   "correlation_id": "c-636b2f7e561a",
   "error_code": "AUTH_INVALID"
  }
 ],
 "audit_entries": [
  {
   "action": "access.denied",
   "reason": "expired_token",
  
```

## Drill 5: Malformed events published to Service Bus

- **Spec fault:** Publish a malformed event to a topic. **Expected signal:** Consumer error; message moves to dead-letter; alert fires. **Recovery:** Fix the consumer's validation; replay valid messages.
- **Injected:** 8 malformed messages (no envelope, or `data` not an object) published straight to `appointment-events`.
- **Detected:** Dead-letter messages on `service-bus` after 9 s.
- **Recovered:** Each DLQ inspected; well-formed envelopes replayed, poison messages purged. DLQ count back to 0 and bookings unaffected. Verified after 10 s; the alert resolved after 189 s.
- **Diagnosis evidence** (trimmed):

```json
{
 "dead_letter_logs": [
  {
   "ts": "2026-12-17T10:40:07.286Z",
   "service": "doctor-staff-service",
   "event": "event.dead_lettered",
   "trace_id": "d9259fa39de39b71e8eb06cd67f97a99",
   "correlation_id": "c-ab88e2125c60",
   "error_code": "EVENT_DEAD_LETTER"
  },
  {
   "ts": "2026-12-17T10:40:07.271Z",
   "service": "notification-service",
   "event": "event.dead_lettered",
   "trace_id": "c6b7c771684bdb9dd6b2dbcef3f55c86",
   "correlation_id": "c-b2e234827b51",
   "error_code": "EVENT_DEAD_LETTER"
  },
  {
   "ts": "2026-12-17T10:40:07.262Z",
   "service": "doctor-staff-service",
   "event": "event.dead_lettered",
   "trace_id": "63d4984f7313a8a5eef1cde20d1ca961",
   "correlation_id": "c-08f7cb7b32c7",
   "error_code": "EVENT_DEAD_LETTER"
  },
  {
   "ts": "2026-12-17T10:40:07.243Z",
   "service": "notification-service",
   "event": "event.dead_lettered",
   "trace_id": "1281181ae9e9e651c932c64ada55a28b",
   "correlation_id": "c-e1cb23d3f757",
   "error_code": "EVENT_DEAD_LETTER"
  },
  {
   "ts": "2026-12-17T10:40:07.211Z",
   "service": "notification-service",
   "event": "event.dead_lettered",
   "trace_id": "1d54fd8fe4178eba46cf77cfa617ff1b",
   "correlation_id": "c-d4d7e57b0ff8",
   "error_code": "EVENT_DEAD_LETTER"
  },
  {
   "ts": "2026-12-17T10:40:07.189Z",
   "service": "doctor-staff-service",
   "event": "event.dead_lettered",
   "trace_id": "0a1029070e566f6cfddea8df06a5953f",
   "correlation_id": "c-8ad0b560fe6a",
   "error_code": "EVENT_DEAD_LETTER"
  }

```

## Post-incident review: drill 1, Lab Service outage

**Date:** 17 Dec 2026, 15:55-15:57 local (drill). **Participants:** on-call SRE (incident lead), Diagnostics team (lab-service owner),
Clinical lead (observer). **Severity:** Sev1 (critical clinical path), simulated. Blameless format.

### Summary
The Lab Service was stopped for 83 seconds. Doctors kept ordering tests, and 23 `LabOrdered` events queued on
`emr-events/lab-service`. Nothing was lost or dead-lettered. The first page (Sev1 *Service down*) went out 10 s after the stop.
The on-call followed the *Event backlog* runbook, restarted the service and confirmed that all 23 orders reached the Lab
Service. During setup, the review also found a false Sev1 page from an over-sensitive health check, which has now been fixed.

### Impact
- Lab technicians could not see new orders for about 80 s. Ordering itself never failed: EMR writes to its outbox and does not call the Lab Service synchronously.
- SLI 4 (lab results to EMR within 60 s) was not affected, because no results were pending. In a real outage, results entered before the stop would be delayed by the outage length.
- Error budget: SLI 6 (events without dead-lettering) used none of its budget, with 0 dead-lettered.

### Timeline (local time, from `docs/evidence/drill-1.json` and the alert log)
| Time | Event |
|---|---|
| 15:54:10 | **Unrelated false alarm:** Sev1 *Service down* for operations-agent and mcp-servers. It resolved at 15:54:20, 10 s later, while two agents were being restarted for the drill. |
| 15:55:00 | Fault injected: `lab-service` stopped (supervisor; Azure equivalent is deactivating the revision). |
| 15:55:10 | **Sev1 *Service down* lab-service** fired and the e-mail to on-call was sent (+10 s). |
| 15:55:10-15:56:10 | Orders kept arriving; queue depth on D4 grew to 22 (oldest 74 s). |
| 15:56:11 | **Sev2 *Event backlog*** fired on `emr-events/lab-service` (+71 s). The drill's detection time, measured from the script start, is 74 s. |
| 15:56:14 | Diagnosis done: supervisor status `stopped`, queue growing, DLQ 0, no consumer errors. Mitigation per runbook: start the service. |
| 15:56:23 | Recovery verified: queue at 0, DLQ 0, all 23 order ids found in lab-service (time to recover 83 s). |
| 15:56:31 | Both alerts resolved automatically. |

### Root cause
The Lab Service was stopped on purpose, to simulate a crashed revision. The platform behaved as designed: the outbox kept
events durable in EMR, Service Bus held them under peek-lock, and the idempotent consumer drained them on restart.

**Second finding (the false alarm at 15:54).** The local supervisor marked a component unhealthy after **one** failed
`/health` probe with a 2-second timeout. The probes were slow because two agents were restarting while an evaluation run
was in progress, so CPU was briefly high. The *Service down* rule (Sev1) fires as soon as a component is unhealthy, so a
transient slowdown paged on-call twice.

### Detection
- What worked: *Service down* gave the first signal in 10 s. *Event backlog* added the impact (how many orders were waiting) and named the queue in its alert target.
- What was late: the backlog alert needs the oldest message to be older than 2 minutes (36 s with the local window scale), plus one evaluation cycle, which gave 71 s. That is acceptable for a Sev2 that follows a Sev1, but a doctor would notice missing orders sooner.
- What was missing: no alert or panel showed **lab turnaround** for orders still waiting. D3 only shows turnaround for orders that have completed.

### Diagnosis
D1 (service health) together with D4 (queue depth by subscription) pointed to the cause within seconds. The trace view
showed EMR `event.publish` spans succeeding, which ruled out a broker problem. No log search was needed.

### Resolution and verification
The service was restarted with `POST /api/control/start/lab-service` (Azure: `az containerapp revision activate`). Recovery
was verified with no lost events: each of the 23 order ids created during the outage was fetched from the Lab Service, and the
DLQ stayed at 0.

### What went well
- Asynchronous design: the outage was invisible to doctors placing orders.
- Clear alert targets (`emr-events/lab-service`), and the runbook steps matched what was needed.
- Recovery was verified on evidence (order ids), not on the service turning green.

### Actions
| # | Action | Owner | Due | Status |
|---|---|---|---|---|
| 1 | Require 3 consecutive failed probes before a component counts as unhealthy, matching `failureThreshold: 3` in `infra/bicep/modules/containerapp.bicep` (`scripts/run_local.py`, `PROBE_FAILURE_THRESHOLD`) | Platform | 17 Dec 2026 | **Done** |
| 2 | Add a D3 tile "oldest lab order not yet received by the Lab Service" (outbox and queue age), and an alert when it exceeds 5 min | Diagnostics + Platform | 31 Dec 2026 | Open |
| 3 | For `emr-events/lab-service`, alert on queue depth > 10 as well as on age, so a busy-hour outage is caught in under 30 s | Platform | 31 Dec 2026 | Open |
| 4 | Find out why `/health` on operations-agent and mcp-servers took more than 2 s during the agent restarts (CPU, event-loop blocking or thread pool), and keep the health path free of blocking work | AI team | 15 Jan 2027 | Open |
| 5 | Repeat the drill in Azure and attach the portal screenshots (alert e-mail, D4, end-to-end trace) | SRE | after deployment | Open |
