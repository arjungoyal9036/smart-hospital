# Service Level Objectives (spec 7.8)

SLI queries are in `infra/monitoring/slo.kql` (one query per SLI, same order as below). SLO tiles are shown on workbook **SH 01 Platform and Service Health** (SLIs 1 to 3 and 7) and **SH 04 Messaging and Workflow** (SLIs 4 to 6). SLI 8 comes from the drill record in `monitoring/runbook.md`.

Error budget = (1 − target) × total events in the window. Budget remaining = 1 − (bad events / error budget).

| # | SLI | Good events | Total events | Target | Window |
|---|---|---|---|---|---|
| 1 | Gateway availability | `AppAvailabilityResults` rows for the gateway health test with `Success == true` | all results of that test | 99.5% | 30 days |
| 2 | Booking latency | `AppRequests` on appointment-service, `Name == 'POST /v1/appointments'`, `DurationMs < 800` | all such requests | 95% | 30 days |
| 3 | Booking success | same requests with `ResultCode` < 500 (4xx such as DB_CONFLICT 409 counts as good) | all such requests | 99% | 30 days |
| 4 | Lab results to EMR in 60 s | `event.consume` spans, AppRoleName `emr-service`, `event_type == 'LabResultReady'`, `latency_ms <= 60000` | all such spans | 95% | 7 days |
| 5 | Critical alerts to doctor in 1 min | `event.consume` spans, AppRoleName `notification-service`, `event_type == 'CriticalLabValueDetected'`, `latency_ms <= 60000` and successful | all such spans | 99% | 7 days |
| 6 | Events processed without dead-lettering | consumed events (`event.consume` spans) minus dead-lettered (`sum(sh.events.dead_lettered)`) | consumed events | 99.9% | 7 days |
| 7 | Agent requests without system error | `sh.agent.runs` with status `ok` or `blocked` (a guardrail block is correct behaviour) | all `sh.agent.runs` | 97% | 7 days |
| 8 | Time to detect a simulated incident | alert fired minus fault injected | each drill | 5 min or less | per drill |

## Error budget examples

- SLI 1: 30 days × 288 tests/day × 3 locations ≈ 25,920 results. Budget 0.5% ≈ 130 failed results, which is about 3.6 hours of single-location outage or 1.2 hours of full outage.
- SLI 2: at 2,000 bookings in 30 days, budget = 100 bookings slower than 800 ms.
- SLI 3: at 2,000 bookings, budget = 20 5xx responses.
- SLI 5: at 50 critical alerts in 7 days, budget = 0.5 alert. In practice **any** late critical alert exhausts the budget, which is why `sh-critical-lab-late` is Sev 1.
- SLI 6: at 10,000 events per week, budget = 10 dead-lettered events.

## Burn-rate policy

Burn rate = (bad / total in a lookback) ÷ (1 − target). A rate of 1 spends the budget exactly over the window.

| Burn rate | Lookback | Action |
|---|---|---|
| ≥ 14.4 | 1 h (confirmed over 5 min) | Page (the matching Sev 1/2 alert is already firing: availability, failure rate, dead-letter) |
| ≥ 6 | 6 h | Ticket for the service owner the same day |
| ≥ 1 | 3 days | Review in the weekly ops review |
| Budget exhausted | window | Freeze feature deploys for that service; only reliability fixes ship until the budget recovers |

`slo.kql` returns `sli`, `good`, `total`, `sli_value`, `target`, `budget_remaining` per SLI, so the workbook tiles show the current value and remaining budget. Run with the time range set to the SLO window (30 d or 7 d).

## Assumptions

- The custom spans `event.consume` carry `event_type` and `latency_ms` (publish-to-consume). See the telemetry contract in `infra/monitoring/` and the error catalogue.
- Synthetic traffic (smoke tests, web tests) is included. Exclude it with `Properties.synthetic` if the app tags it.
