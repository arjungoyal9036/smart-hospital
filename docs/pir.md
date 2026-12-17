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
