# Error Catalogue (spec 7.9)

Every handled error carries one of these codes. The code appears in:
- the HTTP error response body
- the structured log line (`Properties.error_code` in `AppTraces`)
- the active span (`error.code` attribute, with exception recorded), so App Insights > Failures can group by it.

Query: `monitoring/queries/17-error-codes-by-service.kql`. Dashboard: SH 02 *Error codes by operation*.

## Standard error response

```json
{
  "error": {
    "code": "DB_CONFLICT",
    "message": "The selected slot is no longer available.",
    "correlation_id": "c-8841"
  }
}
```
`message` is safe for end users and contains no personal or clinical data. The `x-correlation-id` response header carries the same id.

## Codes

| Code | Meaning | HTTP | Retry? | Alert |
|---|---|---|---|---|
| DEP_TIMEOUT | Outbound call to another service exceeded its timeout | 504 | Yes: backoff (3 attempts, jittered) for idempotent calls; circuit breaker opens after repeated failures | `sh-dependency-errors-sustained` (>20 / 15 min) |
| DEP_UNAVAILABLE | Downstream refused the connection or returned 5xx, or the circuit is open | 503 | Yes: backoff, circuit breaker; serve fallback where defined | `sh-dependency-errors-sustained` |
| DB_ERROR | Database connection or query failure | 503 | Connection errors: yes (backoff); other: no | `sh-dependency-errors-sustained`, `sh-database-pressure` |
| DB_CONFLICT | Concurrent update, e.g. double booking of a slot (unique constraint) | 409 | No: the client chooses another slot | None |
| EVENT_PUBLISH_FAILED | Outbox relay could not send to Service Bus | n/a (background); 202 already returned | Yes: the relay retries with backoff; the row stays unsent | `sh-event-publish-failed` |
| EVENT_DEAD_LETTER | Consumer gave up on a message (max delivery count 5, or poison/invalid) | n/a | Messages are retried up to 5 times by Service Bus, then dead-lettered; replay after the fix | `sh-dead-letter-burst`, `sh-dead-letter-aged` |
| AUTH_INVALID | Missing, expired, malformed or badly signed token; or failed login | 401 | No | `sh-suspicious-access-burst` (on spike) |
| AUTH_FORBIDDEN | Valid token but the role or patient scope does not permit the action | 403 | No | `sh-suspicious-access-burst` (on spike) |
| VALIDATION_ERROR | Request body, parameters or event payload fails schema validation | 422 (400 for malformed JSON) | No | None (dead-letter alerts if inside a consumer) |
| LLM_RATE_LIMIT | Azure OpenAI returned 429 | 503 to the client if retries are exhausted (agent replies with a friendly message) | Yes: honour `retry-after`, backoff, max 3 | `sh-llm-throttling`, `sh-dependency-errors-sustained` |
| LLM_TIMEOUT | Model call exceeded its timeout | 504 (friendly message in chat) | Yes: once, then fall back | `sh-dependency-errors-sustained` |
| GUARDRAIL_BLOCKED | A safety rule stopped an input, output or action | 200 with a refusal message (chat), or 422 for a blocked tool action | No | `sh-guardrail-spike` (on spike) |
| APPROVAL_EXPIRED | A human did not approve within `APPROVAL_TIMEOUT_MIN` | 409 when acting on an expired approval | No: escalate (persisted to `failed_work`) | `sh-dependency-errors-sustained` (if sustained) |
| CONFIG_ERROR | Required setting or secret missing or invalid at startup or first use | 500; `/ready` returns 503 | No | `sh-config-error` (Sev 1) |
| NOT_FOUND | The requested record does not exist (or is outside the caller's scope, reported as not found) | 404 | No | None |
| INVALID_STATE | The action is not allowed in the record's current state (e.g. dispense before review, close an encounter twice) | 409 | No | None |
| SLOT_UNAVAILABLE | The chosen slot is in the past, blocked or outside working hours (07:00-21:00) | 409 | No: pick another slot | None |
| RATE_LIMITED | Caller exceeded the gateway / APIM rate limit | 429 with `retry-after` | Yes: after `retry-after` | `sh-suspicious-access-burst` if sustained |
| SOURCE_BLOCKED | Client address blocked by incident response (gateway blocklist / APIM `ip-filter`) | 403 | No | None (the block is itself the mitigation of `sh-suspicious-access-burst`) |
| DEP_ERROR | Downstream returned an unexpected 4xx/5xx body that could not be mapped | 502 | Idempotent calls: yes, once | `sh-dependency-errors-sustained` |
| EVENT_CONSUME_FAILED | A consumer raised while handling an event; the message is abandoned and redelivered | n/a | Yes: Service Bus redelivery, max 5, then EVENT_DEAD_LETTER | `sh-dead-letter-burst` (after 5 deliveries) |
| NOTIFICATION_FAILED | The SMS/e-mail provider failed after 3 attempts; stored in `failed_work` for redrive | n/a (background) | Yes: `POST /admin/redrive/<id>` after the provider recovers | `sh-high-failure-rate` on notification-service |
| LLM_ERROR / LLM_UNAVAILABLE | Model call failed (wrong deployment 404, auth, content filter) or the model endpoint is unreachable | 200 with a friendly message in chat; 503 for tasks | 404/401: no (configuration); 5xx: once | `sh-agent-failures`, `sh-config-error` |
| TOOL_ERROR | An MCP tool call failed (business API error or tool not allowed for the agent) | 200 with a friendly message, or 403 for a disallowed tool | No | `sh-agent-failures` if sustained |
| INTERNAL_ERROR | Unhandled exception (bug); the response carries only the correlation id | 500 | No | `sh-high-failure-rate` |

## Example log lines (spec 7.4 schema, synthetic)

```json
{"ts":"2026-12-17T09:20:01Z","level":"WARNING","service":"appointment-service","event":"dependency.call_failed","trace_id":"4bf92f3577b34da6a3ce929d0e0e4736","correlation_id":"c-9001","user_role":"patient","operation":"GET doctor-staff-service /v1/doctors/D-17/slots","duration_ms":3001,"status":504,"error_code":"DEP_TIMEOUT"}
{"ts":"2026-12-17T09:20:05Z","level":"ERROR","service":"appointment-service","event":"dependency.call_failed","trace_id":"4bf92f3577b34da6a3ce929d0e0e4736","correlation_id":"c-9001","operation":"GET doctor-staff-service /v1/doctors/D-17/slots","duration_ms":2,"status":503,"error_code":"DEP_UNAVAILABLE"}
{"ts":"2026-12-17T09:21:10Z","level":"ERROR","service":"lab-service","event":"db.error","trace_id":"9a1c0d2e3f4a5b6c7d8e9f0a1b2c3d4e","correlation_id":"c-9002","operation":"POST /v1/lab/orders/LO-311/results","duration_ms":5012,"status":503,"error_code":"DB_ERROR","exception":"OperationalError: connection timeout"}
{"ts":"2026-12-17T09:22:42Z","level":"INFO","service":"appointment-service","event":"appointment.conflict","trace_id":"0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e","correlation_id":"c-9003","patient_ref":"p_7f3a91","user_role":"patient","operation":"POST /v1/appointments","duration_ms":38,"status":409,"error_code":"DB_CONFLICT"}
{"ts":"2026-12-17T09:23:00Z","level":"ERROR","service":"emr-service","event":"event.publish_failed","trace_id":"1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f","correlation_id":"c-9004","operation":"outbox.relay PrescriptionIssued","duration_ms":10003,"status":"failed","error_code":"EVENT_PUBLISH_FAILED"}
{"ts":"2026-12-17T09:24:30Z","level":"ERROR","service":"emr-service","event":"event.dead_lettered","trace_id":"2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a","correlation_id":"c-9005","operation":"consume lab-events/emr-service LabResultReady","status":"dead_lettered","error_code":"EVENT_DEAD_LETTER","event_type":"LabResultReady","delivery_count":5}
{"ts":"2026-12-17T09:25:00Z","level":"WARNING","service":"patient-service","event":"auth.token_invalid","trace_id":"3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b","correlation_id":"c-9006","operation":"GET /v1/patients/{id}","duration_ms":1,"status":401,"error_code":"AUTH_INVALID"}
{"ts":"2026-12-17T09:25:02Z","level":"WARNING","service":"identity-service","event":"auth.login_failed","trace_id":"4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c","correlation_id":"c-9007","operation":"POST /v1/auth/login","duration_ms":210,"status":401,"error_code":"AUTH_INVALID","reason":"bad_password"}
{"ts":"2026-12-17T09:26:11Z","level":"WARNING","service":"emr-service","event":"access.denied","trace_id":"5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d","correlation_id":"c-9008","patient_ref":"p_2c81de","user_role":"receptionist","operation":"GET /v1/encounters/{id}","status":403,"error_code":"AUTH_FORBIDDEN","audit":true}
{"ts":"2026-12-17T09:27:00Z","level":"INFO","service":"patient-service","event":"request.invalid","trace_id":"6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d1e","correlation_id":"c-9009","user_role":"receptionist","operation":"POST /v1/patients","duration_ms":4,"status":422,"error_code":"VALIDATION_ERROR"}
{"ts":"2026-12-17T09:28:15Z","level":"WARNING","service":"concierge-agent","event":"llm.call_failed","trace_id":"7c8d9e0f1a2b3c4d5e6f7a8b9c0d1e2f","correlation_id":"c-9010","user_role":"patient","operation":"llm.call chat","duration_ms":812,"status":429,"error_code":"LLM_RATE_LIMIT"}
{"ts":"2026-12-17T09:28:50Z","level":"WARNING","service":"triage-agent","event":"llm.call_failed","trace_id":"8d9e0f1a2b3c4d5e6f7a8b9c0d1e2f3a","correlation_id":"c-9011","operation":"llm.call chat","duration_ms":30000,"status":504,"error_code":"LLM_TIMEOUT"}
{"ts":"2026-12-17T09:29:30Z","level":"WARNING","service":"orchestrator-agent","event":"guardrail.blocked","trace_id":"9e0f1a2b3c4d5e6f7a8b9c0d1e2f3a4b","correlation_id":"c-9012","user_role":"patient","operation":"guardrail.check","status":"blocked","error_code":"GUARDRAIL_BLOCKED","rule":"no_diagnosis"}
{"ts":"2026-12-17T09:45:00Z","level":"WARNING","service":"orchestrator-agent","event":"approval.expired","trace_id":"0f1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c","correlation_id":"c-9013","patient_ref":"p_7f3a91","user_role":"doctor","operation":"approval.wait","duration_ms":1800000,"status":"expired","error_code":"APPROVAL_EXPIRED"}
{"ts":"2026-12-17T09:30:00Z","level":"CRITICAL","service":"concierge-agent","event":"config.invalid","trace_id":"1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d","correlation_id":"startup","operation":"startup","status":"failed","error_code":"CONFIG_ERROR","exception":"Missing setting: AOAI_ENDPOINT"}
```

Rules: never put names, phone numbers, insurance ids, lab values, prompt text or secret values in `message`/`exception`. Name the missing setting, never its value.
