# Smart Hospital Platform: On-call Runbook

Every alert rule in `infra/monitoring/alerts.bicep` (and the budget in `infra/monitoring/budget.bicep`) has a section below. Each alert's description and the `runbook` custom property in its action payload link to that section's anchor (`monitoring/runbook.md#<alert-name>`).

All data is synthetic. Never paste patient names, contact details or clinical text into tickets or chat. Use `correlation_id` and `patient_ref` only.

## Common variables

```bash
RG=rg-smarthospital-dev
LAW=$(az monitor log-analytics workspace list -g $RG --query "[0].name" -o tsv)
SB=$(az servicebus namespace list -g $RG --query "[0].name" -o tsv)
PG=$(az postgres flexible-server list -g $RG --query "[0].name" -o tsv)
APIM=$(az apim list -g $RG --query "[0].name" -o tsv)
GW_FQDN=$(az containerapp show -g $RG -n gateway --query properties.configuration.ingress.fqdn -o tsv)
```

Dashboards are the Azure Workbooks **SH 01 Platform and Service Health** through **SH 06 Security and Audit** (Portal > Monitor > Workbooks, or the resource group). Saved queries are in the query pack **qp-smarthospital** (Log Analytics > Queries > Query packs) and in `monitoring/queries/*.kql`.

## Generic procedures (used by several alerts)

**Roll back to the previous revision**
```bash
APP=appointment-service
az containerapp revision list -g $RG -n $APP --query "[].{name:name,active:properties.active,traffic:properties.trafficWeight,created:properties.createdTime,health:properties.healthState}" -o table
PREV=<previous healthy revision name>
az containerapp revision activate -g $RG -n $APP --revision $PREV
az containerapp ingress traffic set -g $RG -n $APP --revision-weight $PREV=100
# optional: deactivate the bad one
az containerapp revision deactivate -g $RG -n $APP --revision <bad revision>
```

**Restart / scale**
```bash
az containerapp revision restart -g $RG -n $APP --revision $(az containerapp show -g $RG -n $APP --query properties.latestReadyRevisionName -o tsv)
az containerapp update -g $RG -n $APP --min-replicas 2 --max-replicas 10
```

**Inspect container logs**
```bash
az containerapp logs show -g $RG -n $APP --type console --tail 100
az containerapp logs show -g $RG -n $APP --type system --tail 100
```

**Dead-letter counts per subscription**
```bash
az servicebus topic subscription show -g $RG --namespace-name $SB --topic-name lab-events -n emr-service \
  --query "countDetails.{active:activeMessageCount,deadLetter:deadLetterMessageCount}" -o table
# all subscriptions
for t in $(az servicebus topic list -g $RG --namespace-name $SB --query "[].name" -o tsv); do
  az servicebus topic subscription list -g $RG --namespace-name $SB --topic-name $t \
    --query "[].{topic:'$t',sub:name,active:countDetails.activeMessageCount,dlq:countDetails.deadLetterMessageCount}" -o table
done
```

**Re-drive failed work** (dead-lettered events, failed notifications, expired approvals are persisted in each service's `failed_work` table). Through the gateway with an `sre` or `administrator` token:
```bash
# <api> = identity | patient | doctor-staff | appointment | emr | lab | pharmacy | billing | bed-ward | notification
curl -s -H "Authorization: Bearer $TOKEN" https://$GW_FQDN/api/<api>/admin/failed-work                 # list failed work items
curl -s -X POST -H "Authorization: Bearer $TOKEN" https://$GW_FQDN/api/notification/admin/redrive/<id>  # re-send a failed notification
# Dead-lettered events: inspect / re-submit from the subscription's DLQ (Service Bus Explorer in the portal, or):
az servicebus topic subscription show -g $RG --namespace-name $SB --topic-name <topic> -n <subscription> --query countDetails
# Locally: GET  http://localhost:8020/subscriptions/<topic>/<sub>/deadletter
#          POST http://localhost:8020/subscriptions/<topic>/<sub>/deadletter/replay   (after the fix)  | .../purge (poison)
```
Consumers are idempotent (processed `event_id` table), so re-driving an already-processed event is safe.

---

## Alert index

| Alert | Sev | Spec 7.7 row | Escalate to |
|---|---|---|---|
| [sh-service-down-gateway-health](#sh-service-down-gateway-health) | 1 | Service down | Service owner (gateway) |
| [sh-service-down-search-slots](#sh-service-down-search-slots) | 1 | Service down | Service owner (appointment) |
| [sh-no-healthy-replica-&lt;app&gt;](#sh-no-healthy-replica-app) | 1 | Service down | Service owner |
| [sh-high-failure-rate](#sh-high-failure-rate) | 2 | High failure rate | Service owner |
| [sh-booking-latency-p95](#sh-booking-latency-p95) | 3 | Booking latency | Appointment service owner |
| [sh-dead-letter-aged](#sh-dead-letter-aged) | 2 | Dead-letter messages | Consuming service owner |
| [sh-dead-letter-burst](#sh-dead-letter-burst) | 2 | Dead-letter messages | Consuming service owner |
| [sh-event-backlog-critical](#sh-event-backlog-critical) | 2 | Event backlog | Platform owner |
| [sh-event-backlog-age](#sh-event-backlog-age) | 2 | Event backlog | Platform owner |
| [sh-critical-lab-late](#sh-critical-lab-late) | 1 | Critical lab alert late | Clinical lead and lab service owner |
| [sh-container-restarts-&lt;app&gt;](#sh-container-restarts-app) | 2 | Container instability | Service owner |
| [sh-database-pressure](#sh-database-pressure) | 3 | Database pressure | Platform owner |
| [sh-llm-throttling](#sh-llm-throttling) | 3 | LLM throttling | Platform owner |
| [sh-guardrail-spike](#sh-guardrail-spike) | 3 | Guardrail spike | AI tech lead |
| [sh-suspicious-access-burst](#sh-suspicious-access-burst) | 2 | Suspicious access | Security contact |
| [sh-after-hours-restricted-access](#sh-after-hours-restricted-access) | 2 | Suspicious access | Security contact |
| [sh-token-budget-daily](#sh-token-budget-daily) | 3 | Token or cost budget | AI tech lead |
| [budget-smarthospital](#budget-smarthospital) | 3 | Token or cost budget | Platform owner / project lead |
| [sh-agent-failures](#sh-agent-failures) | 3 | Supports drill 3 | AI tech lead |
| [sh-config-error](#sh-config-error) | 1 | Error taxonomy: CONFIG_ERROR | Service owner |
| [sh-event-publish-failed](#sh-event-publish-failed) | 2 | Error taxonomy: EVENT_PUBLISH_FAILED | Producing service owner |
| [sh-dependency-errors-sustained](#sh-dependency-errors-sustained) | 3 | Error taxonomy: "if sustained" | Service owner |

---

<a id="sh-service-down-gateway-health"></a>
## sh-service-down-gateway-health (Sev 1)

**Meaning:** The standard availability test `GET https://<gateway-fqdn>/health` failed from at least 2 of 3 test locations within 5 minutes. The public entry point is unavailable to users.

**Confirm**
1. App Insights > Availability: which locations fail, and the status code or timeout.
2. Workbook **SH 01**, panels *Availability tests* and *Replicas and restarts per service*. Query `monitoring/queries/16-availability.kql`.
3. `curl -sv https://$GW_FQDN/health` from your machine. Then `az containerapp show -g $RG -n gateway --query "{state:properties.runningStatus,rev:properties.latestReadyRevisionName}"`.
4. Was there a deployment in the last hour? `az containerapp revision list -g $RG -n gateway -o table` (SH 01 panel *Deployment revision*).

**Mitigate:** If a recent revision is at fault, roll back (generic procedure). If replicas are crash-looping, read the system logs (image pull error, failed probes, missing secret means CONFIG_ERROR). Restart the revision. If the load is the cause, scale up with `--min-replicas 2`.

**Escalate:** Gateway service owner after 15 minutes without recovery. Sev 1: page immediately.

<a id="sh-service-down-search-slots"></a>
## sh-service-down-search-slots (Sev 1)

**Meaning:** The synthetic transaction `GET https://<apim>.azure-api.net/appointment/v1/appointments/slots?department=...` failed from 2 or more locations. Patients cannot search slots. The fault is in APIM, the gateway, appointment-service, doctor-staff-service or the appointment database.

**Confirm**
1. Is `sh-service-down-gateway-health` also firing? If so, work the gateway first.
2. App Insights > Failures, filtered on `appointment-service`. Use the end-to-end transaction for a failed test run to see which hop failed.
3. Queries `01-failure-rate-per-service.kql` and `17-error-codes-by-service.kql`. Look for DEP_TIMEOUT or DB_ERROR.
4. APIM: `az apim show -g $RG -n $APIM --query provisioningState`. A 401 on the test means the slot route lost anonymous access or the synthetic token expired.

**Mitigate:** Roll back appointment-service or doctor-staff-service if one was recently deployed. Restart. Check database pressure (see `sh-database-pressure`).

**Escalate:** Appointment service owner.

<a id="sh-no-healthy-replica-app"></a>
## sh-no-healthy-replica-&lt;app&gt; (Sev 1, one rule per container app)

**Meaning:** The maximum `Replicas` metric for the app was below 1 for 5 minutes. No replica is running. Causes include a deactivated revision, a crash loop, a failed image pull or failed probes.

**Confirm**
1. Workbook **SH 01** *Replicas and restarts per service*.
2. `az containerapp revision list -g $RG -n <app> -o table` shows active revisions and their health state.
3. `az containerapp logs show -g $RG -n <app> --type system --tail 50`. Look for `ImagePullBackOff`, `ProbeFailed` or `ContainerTerminated`.

**Mitigate:** Activate the last healthy revision (`az containerapp revision activate`) and route traffic to it. Fix the image or secret and redeploy. If Key Vault reference resolution fails, check the identity's *Key Vault Secrets User* role.

**Escalate:** Service owner.

<a id="sh-high-failure-rate"></a>
## sh-high-failure-rate (Sev 2)

**Meaning:** For a service (`AppRoleName` dimension), more than 5 percent of requests failed over 5 minutes, with at least 20 requests in the window.

**Confirm**
1. Workbook **SH 01** *Request rate, failure rate, p95* and **SH 02** *Error codes by operation*.
2. Queries `01-failure-rate-per-service.kql`, `17-error-codes-by-service.kql`, `02-p95-latency-by-operation.kql`.
3. App Insights > Failures > top exception types. Use the application map to find a red downstream edge.
4. Recent deployment? Compare the alert start time with the revision `createdTime`.

**Mitigate:** If a recent revision is at fault, roll back. If the errors are DEP_* errors, fix the downstream service (its circuit breaker should already be open). If they are DB_*, see `sh-database-pressure`. If they are AUTH_INVALID, check JWT secret rotation and the APIM named value `jwt-signing-key-b64`.

**Escalate:** Service owner.

<a id="sh-booking-latency-p95"></a>
## sh-booking-latency-p95 (Sev 3)

**Meaning:** p95 of `POST /v1/appointments` on appointment-service was above 800 ms over 10 minutes. This threatens the booking SLO (95 percent under 800 ms).

**Confirm**
1. Workbook **SH 02** *Top slow operations* and *Database query duration and connections*.
2. Queries `02-p95-latency-by-operation.kql` and `07-slowest-endpoints.kql`.
3. Open a slow transaction in App Insights. Determine whether the time is in a `db.query` span, a call to doctor-staff-service, or `event.publish`/outbox.

**Mitigate:** Slow `db.query` means following `sh-database-pressure` and killing long-running queries. A slow downstream call means scaling that service. As a short-term fix, scale appointment-service: `az containerapp update -g $RG -n appointment-service --min-replicas 2 --max-replicas 10`.

**Escalate:** Appointment service owner.

<a id="sh-dead-letter-aged"></a>
## sh-dead-letter-aged (Sev 2)

**Meaning:** The Service Bus `DeadletteredMessages` metric stayed above 0 for the whole 15-minute window. At least one dead-letter message is older than 15 minutes and has not been handled.

**Confirm**
1. Workbook **SH 04** *Active and dead-letter messages per subscription*. Queries `06-servicebus-dead-letter.kql` and `10-dead-letter-by-event-type.kql`.
2. Find the subscription with the dead-letter count (generic procedure above).
3. Peek at the DLQ in the Portal (Service Bus Explorer > subscription > Dead-letter). Read `DeadLetterReason` and `DeadLetterErrorDescription`, plus the `event_type` and `event_id` application properties. Do not copy message bodies outside the portal.
4. Decide whether this is one bad message (schema or validation, such as drill 5) or a broken consumer (many messages, `MaxDeliveryCountExceeded`).

**Mitigate:** For a broken consumer, fix it or roll it back, then re-drive from `failed_work` (generic procedure) or resubmit from the DLQ with Service Bus Explorer. For a poison message, record it in the incident ticket, then complete or delete it after review. Do not replay it.

**Escalate:** Owner of the consuming service (the subscription name is the service name).

<a id="sh-dead-letter-burst"></a>
## sh-dead-letter-burst (Sev 2)

**Meaning:** More than 5 events were dead-lettered in 10 minutes (sum of the custom metric `sh.events.dead_lettered`, by `event_type` and `service`).

**Confirm:** Query `10-dead-letter-by-event-type.kql`. Workbook **SH 04**. Check `AppTraces` for `event.dead_lettered` and its `error_code`. Then follow the `sh-dead-letter-aged` steps.

**Mitigate:** If one consumer is failing everything, roll that consumer back. To stop more messages being dead-lettered while you fix it, deactivate the consumer's revision. Messages then wait in the active queue instead.

**Escalate:** Consuming service owner.

<a id="sh-event-backlog-critical"></a>
## sh-event-backlog-critical (Sev 2)

**Meaning:** `ActiveMessages` on `lab-events`, `emr-events` or `pharmacy-events` stayed above 0 for 5 minutes. A clinical-critical consumer is not keeping up or is down. This is a conservative proxy for "oldest message age above 2 minutes".

**Confirm**
1. Workbook **SH 04** *Active messages*, *Publish versus consume rate*, *Event end-to-end latency*.
2. Count the active messages for each subscription on those topics (generic procedure).
3. Are consumer replicas running? `az containerapp replica list -g $RG -n lab-service -o table` (repeat for emr-service, pharmacy-service).
4. Query `15-outbox-backlog.kql` to see whether producers are also lagging.

**Mitigate:** Start or scale the consumer. lab-service has a Service Bus scale rule; raise `--max-replicas`. Fix the slow database query. If needed, temporarily pause producers by scaling the producer's outbox relay to 0. Confirm that the backlog drains and that no events were lost (published count equals consumed count in `01`/SH 04).

**Escalate:** Platform owner.

<a id="sh-event-backlog-age"></a>
## sh-event-backlog-age (Sev 2)

**Meaning:** An `event.consume` span recorded `latency_ms` above 120000 (2 minutes from `occurred_at` to consumption) for a lab or prescription event type (LabOrdered, LabResultReady, CriticalLabValueDetected, PrescriptionIssued, MedicationDispensed).

**Confirm:** Workbook **SH 04** *Event end-to-end latency*. Query `15-outbox-backlog.kql`. For one affected flow, run `03-follow-business-flow.kql` with its `correlation_id` to see where time was spent: in the outbox (not yet published) or in the queue.

**Mitigate:** Same as `sh-event-backlog-critical`. If the time was spent in the outbox, check the producer's relay loop and the Service Bus sender role.

**Escalate:** Platform owner.

<a id="sh-critical-lab-late"></a>
## sh-critical-lab-late (Sev 1)

**Meaning:** A `CriticalLabValueDetected` was not acknowledged by a doctor within the target time. Either `sh.lab.critical_alerts{status=late}` was greater than 0, or a `lab.critical.detected` log had no matching `lab.critical.acknowledged` (same `correlation_id`) after 15 minutes. **This is a patient-safety alert.**

**Confirm**
1. Query `11-critical-lab-ack-time.kql`. It lists unacknowledged `correlation_id` values and their ages.
2. Run `03-follow-business-flow.kql` for that `correlation_id`. Trace lab-service `event.publish`, then notification-service and lab-results-agent `event.consume`, then the notification send, then acknowledgement.
3. Workbook **SH 03** *Critical alerts and acknowledgement time*. **SH 04** for backlog on `lab-events`.

**Mitigate:** **First, the clinical action:** the clinical lead phones the ordering doctor, using the order reference from the Lab UI rather than telemetry. Then re-send the alert manually (re-drive the notification from notification-service `failed_work`) and fix the failing hop (consumer down: see backlog; notification provider failing: DEP_UNAVAILABLE).

**Escalate:** Clinical lead **and** lab and notification service owners, immediately.

<a id="sh-container-restarts-app"></a>
## sh-container-restarts-&lt;app&gt; (Sev 2, one rule per container app)

**Meaning:** The total `RestartCount` was above 3 in 15 minutes. The container is crash-looping or failing liveness probes.

**Confirm:** Workbook **SH 01** *Replicas and restarts*, *CPU and memory*. Run `az containerapp logs show -g $RG -n <app> --type system` (look for OOMKilled, ProbeFailed or exit codes) and the console logs for the stack trace. Check whether memory is at its limit.

**Mitigate:** Roll back if a recent revision is at fault. If memory is the cause, run `az containerapp update -g $RG -n <app> --cpu 1.0 --memory 2.0Gi`. If `/ready` is failing because a dependency is down, fix that dependency. Readiness failures do not restart containers, but liveness failures do.

**Escalate:** Service owner.

<a id="sh-database-pressure"></a>
## sh-database-pressure (Sev 3)

**Meaning:** On PostgreSQL Flexible Server, average `cpu_percent` was above 85, or `active_connections` was above 80 percent of `max_connections`, over 10 minutes.

**Confirm**
1. Workbook **SH 02** *Database query duration and connections*. Run `az postgres flexible-server show -g $RG -n $PG --query "{sku:sku.name,state:state}"`.
2. Find long-running queries (connect with an admin from Cloud Shell):
   ```sql
   SELECT pid, datname, state, now()-query_start AS age, left(query,80)
   FROM pg_stat_activity WHERE state <> 'idle' ORDER BY age DESC LIMIT 20;
   ```
3. Use `datname` to identify the service. Check its `db.query` spans in `07-slowest-endpoints.kql`.

**Mitigate:** Terminate runaway queries with `SELECT pg_terminate_backend(<pid>);`. Reduce the connection pool size of the noisy service. Scale up the server temporarily: `az postgres flexible-server update -g $RG -n $PG --sku-name Standard_B2s --tier Burstable`.

**Escalate:** Platform owner.

<a id="sh-llm-throttling"></a>
## sh-llm-throttling (Sev 3)

**Meaning:** Over 10 minutes, `sh.llm.errors{code=429}` was more than 10 percent of `llm.call` spans. Azure OpenAI is throttling the deployment.

**Confirm:** Workbook **SH 05** *Model latency and 429 rate*, *Tokens per agent*. Query `12-token-cost-per-agent-per-day.kql` (which agent is consuming). Check the quota: `az cognitiveservices account deployment list -g $RG -n <aoai> --query "[].{name:name,capacity:sku.capacity}" -o table`.

**Mitigate:** Reduce agent parallelism (lower the agent `--max-replicas`). Lower `MAX_TOKENS_PER_REQUEST`. Increase deployment capacity: `az cognitiveservices account deployment create ... --sku-capacity <n>`, within quota. Booking falls back to the rule-based flow automatically. Verify that it does.

**Escalate:** Platform owner.

<a id="sh-guardrail-spike"></a>
## sh-guardrail-spike (Sev 3)

**Meaning:** Guardrail blocks in the last hour were more than 3 times the hourly average of the previous 24 hours.

**Confirm:** Query `13-guardrail-blocks-by-rule.kql`. Workbook **SH 05** *Guardrail blocks by rule*. Identify one rule or many, and one agent or many. Check whether a prompt or model change was deployed recently.

**Mitigate:** If the cause is a deployment (a new prompt), roll back the agent. If it is abuse (prompt injection attempts from one source), see `sh-suspicious-access-burst` and block the source. Guardrails failing closed is correct behaviour. Do not disable them.

**Escalate:** AI tech lead (and the security contact if abuse is suspected).

<a id="sh-suspicious-access-burst"></a>
## sh-suspicious-access-burst (Sev 2)

**Meaning:** More than 10 forbidden or invalid-token attempts (`access.denied`, `auth.token_invalid`/AUTH_INVALID, APIM 401/403) in 5 minutes from one `ClientIP` or one `user_role`.

**Confirm:** Query `05-forbidden-access-by-role.kql`. Workbook **SH 06** *Failed logins and token errors*, *403 by role and service*. Identify the source, the role, which endpoints were targeted, and whether any request succeeded for that source (a 2xx in `AppRequests` for the same ClientIP).

**Mitigate:** Block the source at APIM by adding `<ip-filter action="forbid"><address>x.x.x.x</address></ip-filter>` to `infra/apim/policies/global.xml` and redeploy, or apply it in the portal for speed. Disable the account in identity-service. Rotate `JWT_SECRET` if tokens appear forged with a valid signature. Confirm that no data was returned.

**Escalate:** Security contact.

<a id="sh-after-hours-restricted-access"></a>
## sh-after-hours-restricted-access (Sev 2)

**Meaning:** An audit event (access to restricted data) occurred outside 08:00 to 20:00 IST.

**Confirm:** Query `14-after-hours-restricted-access.kql`. Workbook **SH 06** *After-hours access*. Identify the role, the operation and the patient_ref. Check whether it was a legitimate on-call clinician (ward duty roster).

**Mitigate:** If it is not legitimate, disable the account or token, review the full audit trail for that user_role/session, and inform the security contact.

**Escalate:** Security contact (compliance).

<a id="sh-token-budget-daily"></a>
## sh-token-budget-daily (Sev 3)

**Meaning:** The sum of `sh.llm.tokens` for one agent today exceeded `DAILY_TOKEN_BUDGET`.

**Confirm:** Query `12-token-cost-per-agent-per-day.kql`. Workbook **SH 05** *Tokens and estimated cost*. Look for a loop (repeated `agent.run` for one correlation_id) versus genuine volume.

**Mitigate:** Fix the loop or roll back the agent. Lower `MAX_TOKENS_PER_REQUEST`: `az containerapp update -g $RG -n <agent> --set-env-vars MAX_TOKENS_PER_REQUEST=800`. The application enforces `DAILY_TOKEN_BUDGET` by refusing further LLM calls and falling back to a friendly message.

**Escalate:** AI tech lead.

<a id="budget-smarthospital"></a>
## budget-smarthospital (Sev 3, consumption budget)

**Meaning:** Resource-group cost reached 80 percent or 100 percent of the monthly budget (actual), or is forecast to reach 100 percent.

**Confirm:** Cost Management > Cost analysis for `$RG`, grouped by resource. The usual causes are APIM calls, Azure OpenAI tokens and Log Analytics ingestion.

**Mitigate:** Reduce Log Analytics ingestion (sampling, `LOG_LEVEL=WARNING`), scale agents to `--min-replicas 0`, and lower the token budgets. When the project is idle, run `infra/scripts/destroy.sh`.

**Escalate:** Platform owner and project lead.

<a id="sh-agent-failures"></a>
## sh-agent-failures (Sev 3)

**Meaning:** More than 20 percent of `sh.agent.runs` had `status=failed` over 10 minutes. Blocked runs count as success here.

**Confirm:** Query `04-agent-runs-blocks-approvals.kql`. Workbook **SH 05** *Runs by agent and status*. App Insights exceptions for the agent. Look for LLM_* or CONFIG_ERROR codes (wrong deployment name, which is drill 3).

**Mitigate:** Correct the configuration and deploy a new revision: `az containerapp update -g $RG -n <agent> --set-env-vars CHAT_DEPLOYMENT=<correct>`. Or roll back.

**Escalate:** AI tech lead.

<a id="sh-config-error"></a>
## sh-config-error (Sev 1)

**Meaning:** A component logged `error_code=CONFIG_ERROR`, meaning a required setting or secret is missing or invalid. The component is not working.

**Confirm:** Query `17-error-codes-by-service.kql`, filtered to CONFIG_ERROR. Check the console logs (the setting name is logged; its value is never logged). `az containerapp show -g $RG -n <app> --query properties.template.containers[0].env`. Key Vault: `az keyvault secret list --vault-name <kv> -o table`.

**Mitigate:** Restore the secret or env var. Restart the revision so that Key Vault references re-resolve.

**Escalate:** Service owner.

<a id="sh-event-publish-failed"></a>
## sh-event-publish-failed (Sev 2)

**Meaning:** The outbox relay could not publish to Service Bus (`EVENT_PUBLISH_FAILED`). Events stay in the outbox, so none are lost, but downstream processing is delayed.

**Confirm:** Query `15-outbox-backlog.kql` and `17-error-codes-by-service.kql`. Check that the Service Bus namespace is healthy (`az servicebus namespace show -g $RG -n $SB --query status`), and that the producer identity has *Azure Service Bus Data Sender* on its topic (`az role assignment list --scope <topic id>`).

**Mitigate:** Restore the role or connectivity. The relay retries automatically. Watch `sh.outbox.pending` drain.

**Escalate:** Producing service owner, then platform owner.

<a id="sh-dependency-errors-sustained"></a>
## sh-dependency-errors-sustained (Sev 3)

**Meaning:** More than 20 occurrences of one code (DEP_TIMEOUT, DEP_UNAVAILABLE, DB_ERROR, LLM_RATE_LIMIT, LLM_TIMEOUT, APPROVAL_EXPIRED) from one service in 15 minutes.

**Confirm:** Query `17-error-codes-by-service.kql`. Workbook **SH 02** *Outbound dependency failures*, *Circuit-breaker events* (`circuit.opened`). For APPROVAL_EXPIRED, use `09-approvals-waiting.kql`.

**Mitigate:** For DEP_*, fix or scale the named dependency. For DB_ERROR, see `sh-database-pressure`. For LLM_*, see `sh-llm-throttling`. For APPROVAL_EXPIRED, notify the clinical lead that the approval queue is not being worked, and escalate pending approvals.

**Escalate:** Service owner (clinical lead for APPROVAL_EXPIRED).

---

# Incident drill (spec 7.11)

Run each scenario with a scribe recording UTC timestamps. Before starting, open workbooks SH 01, SH 04 and SH 05, and generate background traffic (`infra/scripts/smoke-test.sh` in a loop, or the scenario scripts). For each drill, capture screenshots of the alert email or notification, the workbook panel, and the end-to-end trace.

Local stack: every scenario is scripted in `python scripts/drill.py <1-5>` (inject, wait, recover). Local alerting is reduced to what the local telemetry collector reports. The Azure steps are the graded run.

## Drill 1: Stop the Lab Service

**Expected:** LabOrdered accumulates on `emr-events/lab-service`. `sh-event-backlog-critical` fires, and `sh-no-healthy-replica-lab-service` and possibly `sh-high-failure-rate` (EMR calls to lab) fire too. Lab turnaround rises on SH 03.

Azure:
```bash
REV=$(az containerapp show -g $RG -n lab-service --query properties.latestReadyRevisionName -o tsv)
az containerapp revision deactivate -g $RG -n lab-service --revision $REV      # inject (note: max-replicas cannot be 0)
# create lab orders (doctor token) via the gateway, e.g. scenario script or:
#   curl -X POST https://$APIM.azure-api.net/emr/encounters/<id>/orders -H "Authorization: Bearer $DOCTOR_TOKEN" -d '{"tests":["HB"]}'
az servicebus topic subscription show -g $RG --namespace-name $SB --topic-name emr-events -n lab-service --query countDetails.activeMessageCount
# recover
az containerapp revision activate -g $RG -n lab-service --revision $REV
```
Verify: the active count drains to 0, the DLQ is 0, and the published count for `LabOrdered` equals the consumed count (SH 04 *Publish versus consume*).

Local: `python scripts/drill.py 1` stops lab-service through the supervisor, keeps ordering tests, waits for the *Event backlog* alert on `emr-events/lab-service`, restarts the service and checks that every order placed during the outage reached the Lab Service (equivalent with Docker: `docker compose stop lab-service` / `start`).

## Drill 2: Slow appointment database

**Expected:** `sh-booking-latency-p95` and `sh-database-pressure` fire. Traces show slow `db.query` spans.

Azure (choose one):
```bash
# a) hold locks / burn CPU on the appointment DB (from Cloud Shell, admin connection)
psql "host=$PG.postgres.database.azure.com dbname=appointment user=pgadmin sslmode=require" \
  -c "BEGIN; LOCK TABLE appointments IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(900); COMMIT;"
# b) or shrink capacity
az postgres flexible-server update -g $RG -n $PG --sku-name Standard_B1ms --tier Burstable
# drive bookings (scenario 1 script / k6) for 10+ minutes
# recover: Ctrl+C / pg_terminate_backend(<pid>), or restore the SKU
az postgres flexible-server update -g $RG -n $PG --sku-name <original sku> --tier <original tier>
```
Compare SH 02 before and after (screenshot both).

Local: `python scripts/drill.py 2` adds 250 ms to every query of the appointment-service database (`POST /admin/chaos {"db_delay_ms": 250}`), books and cancels slots until *Booking latency* fires, then removes the delay and checks that a booking completes in under 800 ms.

## Drill 3: Wrong Azure OpenAI deployment for the Concierge Agent

**Expected:** `sh-agent-failures` fires, along with an LLM error spike (`sh.llm.errors`) and an exception spike in concierge-agent. The chat UI shows a friendly error and booking still works through the portal.

Azure:
```bash
az containerapp update -g $RG -n concierge-agent --set-env-vars CHAT_DEPLOYMENT=does-not-exist --revision-suffix drill3
# send several chat messages through the UI or POST /v1/agents/chat
# recover: new revision with the correct name
az containerapp update -g $RG -n concierge-agent --set-env-vars CHAT_DEPLOYMENT=<chat deployment> --revision-suffix drill3fix
```

Local: `python scripts/drill.py 3` sets a wrong deployment name on the concierge and triage agents (`POST /admin/config`), records what the patient sees in chat, then restores the setting (equivalent with Docker: recreate concierge-agent with `CHAT_DEPLOYMENT=does-not-exist`).

## Drill 4: Expired or forged tokens

**Expected:** `sh-suspicious-access-burst` fires. Failed-login and 403 metrics rise on SH 06, with audit entries. No data is returned.

Azure:
```bash
APIM_URL=https://$APIM.azure-api.net
FORGED="eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4Iiwicm9sZSI6ImFkbWluaXN0cmF0b3IifQ.forged"
for i in $(seq 1 20); do
  curl -s -o /dev/null -w "%{http_code}\n" -H "Authorization: Bearer $FORGED" "$APIM_URL/patient/patients/P-10$((10+i))"
done
# also hit the gateway directly (bypassing APIM) to exercise service-side validation
for i in $(seq 1 20); do curl -s -o /dev/null -w "%{http_code}\n" -H "Authorization: Bearer $FORGED" "https://$GW_FQDN/api/patient/patients/P-1001"; done
```
Every response must be 401 or 403. Recover by blocking the source IP: in APIM add `<ip-filter action="forbid"><address>SOURCE_IP</address></ip-filter>` to the global policy (or `az containerapp ingress access-restriction set ... --action Deny` on the gateway). Confirm with `05-forbidden-access-by-role.kql` that no 2xx responses went to that ClientIP.

Local: `python scripts/drill.py 4` sends 10 expired and 10 forged tokens from the documentation address 203.0.113.50 (as `X-Forwarded-For`), waits for *Suspicious access*, blocks the source with `POST /admin/blocklist` on the gateway, and verifies that the source now gets `403 SOURCE_BLOCKED` and that all 20 attempts were refused with 401.

## Drill 5: Malformed event

**Expected:** The consumer logs a VALIDATION_ERROR and abandons the message. After 5 deliveries it is dead-lettered, and `sh-dead-letter-burst`/`sh-dead-letter-aged` fire.

Azure (the publisher needs *Azure Service Bus Data Sender*; run from Cloud Shell as a deployer):
```python
# pip install azure-servicebus azure-identity
from azure.identity import DefaultAzureCredential
from azure.servicebus import ServiceBusClient, ServiceBusMessage
ns = "<sb-name>.servicebus.windows.net"
with ServiceBusClient(ns, DefaultAzureCredential()) as c, c.get_topic_sender("lab-events") as s:
    s.send_messages(ServiceBusMessage('{"event_type":"LabResultReady","data":"not-an-object"}',
                    application_properties={"event_type": "LabResultReady"}, content_type="application/json"))
```
Watch `az servicebus topic subscription show ... --topic-name lab-events -n emr-service --query countDetails.deadLetterMessageCount`. Recover: fix the consumer's validation (it should dead-letter immediately with reason `VALIDATION_ERROR` rather than retry). Inspect the DLQ, delete the malformed message, and re-drive any valid messages.

Local: `python scripts/drill.py 5` publishes 8 malformed messages to `appointment-events`, waits for *Dead-letter messages*, inspects each subscription's DLQ, replays well-formed envelopes and purges poison messages.

## Drill record

| # | Injected at (UTC) | Alert(s) fired | Alert fired at | Time to detect (target 5 min or less) | Diagnosed at / time to diagnose | Recovered at / time to recover | Lost events? | Screenshots |
|---|---|---|---|---|---|---|---|---|
| 1-5 | see [docs/incident-drill-report.md](../docs/incident-drill-report.md) for the recorded local run (times from `docs/evidence/drill-<n>.json`) | | | | | | | |

Time to detect = alert fired minus injection time. Record it as SLI "Time to detect a simulated incident" in `monitoring/slo.md`.

## Post-incident review template

```
Title / drill #:
Date, participants, roles:
Summary (2-3 sentences):
Impact: users/flows affected, duration, SLOs and error budget consumed
Timeline (UTC): injected / first signal / alert fired / acknowledged / diagnosed / mitigated / resolved
Root cause:
Detection: what monitoring caught (alert, dashboard, trace); what it missed or caught late
Diagnosis: which dashboard/query/trace led to the cause; what was confusing
Resolution and recovery verification (no lost events, no data returned, etc.):
What went well:
What to improve (each with owner and due date):
  - alert thresholds / new alerts
  - dashboard panels / queries
  - runbook steps
  - code or configuration fixes
```
