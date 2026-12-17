# Alert Rules

Source of truth:
- `infra/monitoring/action-group.bicep`: action group `ag-smarthospital` (email on-call + optional Teams/webhook, common alert schema).
- `infra/monitoring/alerts.bicep`: availability (web tests), metric and scheduled-query (KQL) alerts.
- `infra/monitoring/budget.bicep`: consumption budget `budget-smarthospital`.

Every rule targets `ag-smarthospital` and carries a `runbook` link to `monitoring/runbook.md#<rule-name>`.

| Rule | Type | Condition | Window / frequency | Sev | Runbook |
|---|---|---|---|---|---|
| sh-service-down-gateway-health | Availability (standard web test, 3 locations) | `GET <gateway>/health` fails in at least 2 locations | test every 5 min; alert window 5 min / 1 min | 1 | [link](../runbook.md#sh-service-down-gateway-health) |
| sh-service-down-search-slots | Availability (synthetic search slots via APIM) | `GET <apim>/appointment/v1/appointments/slots` fails in at least 2 locations | 5 min / 1 min | 1 | [link](../runbook.md#sh-service-down-search-slots) |
| sh-no-healthy-replica-&lt;app&gt; (one per app) | Metric `Microsoft.App/containerApps` Replicas | Maximum < 1 | 5 min / 1 min | 1 | [link](../runbook.md#sh-no-healthy-replica-app) |
| sh-high-failure-rate | Log (AppRequests) | failed/total > 5% per AppRoleName, total ≥ 20 | 5 min / 5 min | 2 | [link](../runbook.md#sh-high-failure-rate) |
| sh-booking-latency-p95 | Log (AppRequests) | p95 `POST /v1/appointments` > 800 ms | 10 min / 5 min | 3 | [link](../runbook.md#sh-booking-latency-p95) |
| sh-dead-letter-aged | Metric Service Bus DeadletteredMessages | Minimum > 0 (present for the whole window) | 15 min / 5 min | 2 | [link](../runbook.md#sh-dead-letter-aged) |
| sh-dead-letter-burst | Log (AppMetrics `sh.events.dead_lettered`) | sum > 5 | 10 min / 5 min | 2 | [link](../runbook.md#sh-dead-letter-burst) |
| sh-event-backlog-critical | Metric Service Bus ActiveMessages, EntityName in lab-events, emr-events, pharmacy-events | Minimum > 0 | 5 min / 1 min | 2 | [link](../runbook.md#sh-event-backlog-critical) |
| sh-event-backlog-age | Log (`event.consume` spans) | max latency_ms > 120000 for lab/prescription event types | 5 min / 5 min | 2 | [link](../runbook.md#sh-event-backlog-age) |
| sh-critical-lab-late | Log (AppMetrics + AppTraces) | `sh.lab.critical_alerts{status=late}` > 0 or detected without ack after 15 min | 30 min / 5 min | 1 | [link](../runbook.md#sh-critical-lab-late) |
| sh-container-restarts-&lt;app&gt; (one per app) | Metric RestartCount | Total > 3 | 15 min / 5 min | 2 | [link](../runbook.md#sh-container-restarts-app) |
| sh-database-pressure | Log (AzureMetrics, PostgreSQL) | avg cpu_percent > 85 or active_connections > 80% of max | 10 min / 5 min | 3 | [link](../runbook.md#sh-database-pressure) |
| sh-llm-throttling | Log (AppMetrics + llm.call spans) | 429 count / llm calls > 10% | 10 min / 5 min | 3 | [link](../runbook.md#sh-llm-throttling) |
| sh-guardrail-spike | Log (AppMetrics) | blocks last 1 h > 3 × hourly baseline of previous 24 h (min 5) | 1 day / 15 min | 3 | [link](../runbook.md#sh-guardrail-spike) |
| sh-suspicious-access-burst | Log (AppTraces + AppRequests) | > 10 access.denied / AUTH_INVALID / 401 / 403 from one ClientIP or one role | 5 min / 5 min | 2 | [link](../runbook.md#sh-suspicious-access-burst) |
| sh-after-hours-restricted-access | Log (AppTraces audit) | any audit event outside 08:00 to 20:00 IST | 5 min / 5 min | 2 | [link](../runbook.md#sh-after-hours-restricted-access) |
| sh-token-budget-daily | Log (AppMetrics `sh.llm.tokens`) | tokens today per agent > dailyTokenBudget | 1 day / 1 h | 3 | [link](../runbook.md#sh-token-budget-daily) |
| budget-smarthospital | Consumption budget | 80% actual, 100% actual, 100% forecast of monthly amount | monthly | 3 | [link](../runbook.md#budget-smarthospital) |
| sh-agent-failures | Log (AppMetrics `sh.agent.runs`) | failed / total > 20% | 10 min / 5 min | 3 | [link](../runbook.md#sh-agent-failures) |
| sh-config-error | Log (AppTraces) | any `error_code=CONFIG_ERROR` | 5 min / 5 min | 1 | [link](../runbook.md#sh-config-error) |
| sh-event-publish-failed | Log (AppTraces) | `EVENT_PUBLISH_FAILED` count > 0 | 5 min / 5 min | 2 | [link](../runbook.md#sh-event-publish-failed) |
| sh-dependency-errors-sustained | Log (AppTraces) | > 20 of one DEP_*/DB_ERROR/LLM_*/APPROVAL_EXPIRED per service | 15 min / 5 min | 3 | [link](../runbook.md#sh-dependency-errors-sustained) |

Coverage of spec 7.7: Service down (3 rules), High failure rate, Booking latency, Dead-letter messages (aged + burst), Event backlog (depth + age), Critical lab alert late, Container instability, Database pressure, LLM throttling, Guardrail spike, Suspicious access (burst + after-hours), Token or cost budget (daily tokens + monthly budget). Error-taxonomy rows marked "Yes" or "if sustained" in 7.9 are covered by the last three rules.

## Testing every alert (spec Phase 16: "every alert fires and reaches the action group")

Locally, the collector evaluates the same 12 rules every 10 s (windows scaled by `ALERT_WINDOW_SCALE`) and sends each
firing alert to the local action group (visible under *Alerts* in mission control). Evidence from 17 Dec 2026:
`docs/evidence/alert-coverage.json`, with all 12 spec rules fired and notified.

| Rule | How it was triggered |
|---|---|
| Service down, Event backlog | drill 1 (Lab Service stopped) |
| Booking latency, Database pressure | drill 2 (Appointment DB slowed by 250 ms per query) |
| Suspicious access | drill 4 (20 expired / forged tokens from one address) |
| Dead-letter messages | drill 5 (malformed events) |
| Guardrail spike | agent evaluation (safety, injection and privacy sets) |
| High failure rate | `alert_coverage.py`: Pharmacy Service stopped while its queue is called |
| Critical lab alert late | `alert_coverage.py`: acknowledgement target shortened to 20 s (`POST /admin/critical-target` on lab-service), critical K 6.9 left unacknowledged |
| Container instability | `alert_coverage.py`: bed-ward-service process killed 4 times; the supervisor restarts it each time |
| LLM throttling | `alert_coverage.py`: agents return 429 on 60% of model calls (`simulate_429_rate` in `/admin/config`) |
| Token or cost budget | `alert_coverage.py`: daily budget lowered to 1,000 tokens (`/api/ops/admin/token-budget`) |

In Azure, the same check is done with *Test action group* on `ag-smarthospital` and by re-running the drills against
the deployed platform. The test hooks require the `sre` or `administrator` role and default to off.

## Deploy

All rules are deployed by the main template when the apps are deployed:

```bash
az deployment group create -g rg-smarthospital-dev \
  -f infra/bicep/main.bicep -p infra/bicep/main.parameters.json -p deployApps=true imageTag=<sha>
```

`infra/scripts/deploy.sh` does this on the first run (and with `--full`). To redeploy only the monitoring pieces, deploy `infra/monitoring/alerts.bicep` directly with the parameters it declares (workspace, App Insights, action group, Service Bus namespace, container app names, gateway and APIM URLs).

## Test

- Fire a test notification: `az monitor action-group test-notifications create -g rg-smarthospital-dev --action-group ag-smarthospital --alert-type budget` (or use *Test action group* in the portal).
- Before saving a threshold change, run each log rule's KQL in Log Analytics. The rule fires when the query returns rows (or the metric column crosses the threshold).
- End-to-end: run the five drills in `monitoring/runbook.md` and record time to detect.
- List fired alerts: `az monitor alert list` or Portal > Monitor > Alerts.

## Noise-avoidance choices

- Failure-rate alert requires at least 20 requests in the window, so a single failed call on an idle service does not page.
- Availability needs 2 of 3 locations failing, and web tests retry once before reporting failure.
- Restart and replica rules are per app, so one unstable app raises one alert with a clear target.
- Dead-letter uses Minimum > 0 over 15 minutes (persisting, not transient) plus a separate burst rule.
- Guardrail spike compares against a rolling 24 h baseline with a floor of 5 blocks.
- Every rule has `autoMitigate` (it resolves itself when the condition clears), and log rules use one evaluation period with dimension splitting (AppRoleName, agent, source) so each target fires once.
- Severities follow spec 7.7. Only patient-safety and full-outage conditions are Sev 1.
