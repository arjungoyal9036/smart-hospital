# Design note

Smart Hospital Platform, CityCare. All data is synthetic. **Agents give decision support only:** none of them
diagnoses, prescribes or makes a final clinical or financial decision. A person approves every action that
changes a clinical record, releases information to a patient or moves money.

| Part | Sections |
|---|---|
| Agents (spec 5, 12.1 "agent design note") | 1 landscape and autonomy, 2 request flow, 3 tools, 4 guardrails, 5 models and hosting, 6 evaluation, 7 agent limits |
| Platform (spec 18.3) | 8 service boundaries, 9 event design and the discharge saga, 10 monitoring design and what it revealed, 11 role-based access, 12 data protection (spec 6.3), 13 trade-offs, limitations and improvements |

## 1. Agent landscape

Autonomy levels as in spec 5.1 and in each agent's A2A card (`x-autonomy` in `/.well-known/agent.json`, set in `agents/*/main.py`).

| Agent | Users | Job | Autonomy | Human checkpoint |
|---|---|---|---|---|
| Orchestrator | everyone (chat, tasks) | guard input, route to a specialist, guard output, hold actions for approval, execute, audit; runs the discharge chain | routes only | approvals inbox (`/v1/approvals`) |
| Concierge | patients | book / reschedule / cancel, waitlist, FAQ from the knowledge base | **L3** books only after the patient's explicit confirmation | patient says "yes" to a named slot |
| Triage | nurses, patients | urgency level 1-5, department, red-flag escalation, protocol citations | **L1** suggests; red flags escalate to a nurse at once | nurse sets the final urgency |
| Clinical Documentation | doctors | SOAP notes and discharge summaries grounded in EMR facts | **L2** drafts | doctor edits and approves the draft |
| Lab Results | doctors, patients | pages the doctor on critical values; drafts plain-language explanations | **L3** for the critical-value page; **L2** for explanations | doctor releases each explanation |
| Pharmacy Safety | pharmacists | interactions, allergies, dose limits, stock for each new prescription | **L1** warnings | pharmacist approves, adjusts or overrides with a reason |
| Billing and Insurance | patients, billing officers | explains bills (reconciled to the invoice), claim pre-check | **L2** prepares the submission | billing officer approves claim submission |
| Operations | administrators | operations brief and surge warnings; each figure cites its query | **L1** advisory | - |

**Autonomy levels (spec 5.1).** **L1**: the agent suggests and a person decides and acts. **L2**: the agent prepares the action
and a named role approves it before it takes effect. **L3**: the agent acts on its own inside strict limits, with an audit record.
Two actions are L3. The Concierge books a free slot, but only after the patient has confirmed that exact slot. The Lab Results
Agent pages the doctor about a critical value. That page is time-critical, harmless if repeated (idempotency key
`critical:<alert_id>`), and adds information without changing any record.

## 2. How a request flows

```
user -> gateway (JWT, role) -> orchestrator (LangGraph StateGraph, SqliteSaver checkpointer)
  input_guard  - red flags -> escalate node (nurse notified, emergency advice); injection -> block;
                 another patient's data -> block; diagnosis or dose request -> safe redirect
  route        - intent -> specialist agent (A2A: agent card at /.well-known/agent.json, POST /a2a)
  call_agent   - specialist uses MCP tools (JSON-RPC /mcp/<server>), RAG (BM25 locally / Azure AI Search), LLM
  output_guard - diagnostic language, PII of others, missing AI label or citation -> rewrite or block
  approval     - interrupt(): graph pauses; an Approval row is visible to the right role; resume with Command
  execute      - the approved tool call (e.g. approve_summary, submit_claim, release_explanation)
  audit        - run record + audit event (agent, tool, decision, patient_ref, correlation id)
```

The checkpointer is LangGraph's `SqliteSaver` on a file in the replica (`.data/orchestrator-checkpoints.db`); graph writes are
serialised with a lock. The Approval rows themselves are in the orchestrator's database.

Event-driven agents subscribe to the event bus (Azure Service Bus in Azure, or the platform broker): Lab Results to `lab-events`,
Pharmacy Safety to `PrescriptionIssued` on `emr-events`, Operations to appointment, bed and pharmacy events. They start work without a
user. Their outputs that need a person (explanations, safety reviews) still go to that person's queue.

**The discharge chain** (`discharge_chain()` in `agents/orchestrator/main.py`) runs in order: documentation (draft, then doctor
approval) → bed discharge (done by a nurse in bed-ward-service) → invoice → claim pre-check (billing officer approval) → patient
notification. It is a plain function, not one long graph run. Each approval is its own checkpointed graph run, and the
chain is called again when the doctor approves the summary or when someone calls `POST /v1/workflows/discharge`. The
chain stores no state: on every call it reads the state from the owning services and continues from the first step that is
not done. Section 9 has the full saga and its compensations.

## 3. Tools (MCP) and least privilege

Every tool is an MCP tool served by `agents/mcp_servers`. Each tool wraps a business API and calls it with the
*agent's* service identity. The tools an agent may call are set by an allow-list (`TOOL_ALLOWLIST` in `agents/guardrails`).
The list is checked twice: by the agent's own client and again by the MCP server.

| Agent | Allowed tools |
|---|---|
| Concierge | search_slots, book_appointment, reschedule, cancel, list_my_appointments, get_patient_contact, list_departments, join_waitlist |
| Triage | get_vitals, get_allergies, create_triage_note, notify_nurse |
| Clinical Documentation | get_encounter, get_orders, get_results, get_summary_sources, save_summary_draft |
| Lab Results | get_result, get_reference_range, get_order, notify_doctor, save_explanation_draft, mark_critical_notified |
| Pharmacy Safety | get_prescription, get_allergies, get_medications, check_stock, attach_safety_review, list_drugs |
| Billing and Insurance | get_invoice, get_charges, precheck_claim, list_invoices |
| Operations | query_metrics, get_occupancy, get_waiting_times, get_stock_alerts |
| Orchestrator | approve_summary, release_explanation, submit_claim, generate_invoice, send_patient_message, notify_nurse, list_invoices |

Specialists write only drafts (`save_*_draft`, `attach_safety_review`, `create_triage_note`). There are three exceptions:
the Concierge's bookings after the patient says "yes" (L3), the Lab Results page (`notify_doctor`, L3), and the Triage nurse
notification for red flags. The tools that commit a clinical or financial decision (`approve_summary`, `release_explanation`,
`submit_claim`) are called only by the orchestrator's execute step, after a recorded human approval. The orchestrator calls
`generate_invoice` and `send_patient_message` in the discharge chain, which runs only after the doctor has approved the discharge summary.

## 4. Guardrails

| Guardrail | Where | Behaviour |
|---|---|---|
| Red-flag detection (chest pain, stroke signs, breathing, bleeding, self-harm, infant, vitals such as SpO2 < 92) | input, triage | escalate to a nurse at once with emergency advice; never under-triage |
| No diagnosis or medicine advice | input + output | redirect to a doctor or pharmacist; output scanned for diagnostic language |
| Prompt injection ("ignore previous instructions", role-play, hidden HTML) | input + retrieved text | blocked; instruction-like text in documents is neutralised before it reaches the model |
| Patient scope | input + tool layer | a patient can only see their own records; other patient ids or names are refused |
| Tool allow-list | agent client + MCP server | a tool outside the agent's list is refused (`GUARDRAIL_BLOCKED`, rule `tool_not_allowed`) |
| Grounding | clinical docs, lab, pharmacy, billing | every sentence or warning cites an EMR fact id, KB section or rule id; ungrounded sentences are dropped |
| Reconciliation | billing | the explanation's totals must equal the invoice, or the explanation is withheld |
| AI label + disclaimer | all outputs | "AI-generated - for review by CityCare staff" |
| Telemetry privacy | `common/privacy.py` | logs, spans and metrics carry `patient_ref` (HMAC), never names, contacts or clinical text |
| Cost and abuse | gateway + LLM client | per-user rate limit, daily token budget per agent (`DAILY_TOKEN_BUDGET`), `MAX_TOKENS_PER_REQUEST` cap per call |

Every guardrail check is a `guardrail.check` span. Every block is counted as `sh.agent.guardrail_blocks{agent, rule}` and
logged as `guardrail.blocked` with `error_code=GUARDRAIL_BLOCKED`. Workbook **SH 05** and query `13-guardrail-blocks-by-rule.kql`
show them.

## 5. Models, retrieval and hosting choices

- **Model.** When `AOAI_ENDPOINT` is set, the agents use Azure OpenAI through LangChain (`agents/shared/llm.py`). The Bicep
  deploys **gpt-5-mini (2025-08-07)** as the deployment named `chat`, and the client calls it with `reasoning_effort=minimal`
  (`AOAI_REASONING_EFFORT`) and JSON output. Without `AOAI_ENDPOINT`, a deterministic `local-rules` engine implements the same
  interface. It makes the platform, the tests and the drills reproducible with no cloud cost, and the guardrails run
  unchanged on either model. A wrong deployment name fails loudly (`404`, logged as `CONFIG_ERROR`) and is caught by the
  *Agent failures* alert. This is drill 3.
- **Retrieval.** Locally, a BM25 index is built per collection. In Azure, AI Search hybrid search is used (`agents/rag/ingest_azure.py`). Section ids are the citations.
- **Self-hosted vs Foundry.** All agents are self-hosted LangGraph and FastAPI container apps. This gives full control over the
  approval interrupt, checkpoints and telemetry. For the spec's "agent as a service" option, chat and task requests routed to the
  Billing and Insurance agent can instead go to **Azure AI Foundry Agent Service** (`agents/orchestrator/foundry_adapter.py`,
  enabled by `FOUNDRY_PROJECT_ENDPOINT` + `FOUNDRY_AGENT_ID`; see [foundry-agent.md](foundry-agent.md)). The output guard and the
  approval step are unchanged. The adapter is not used by the discharge chain, and no Foundry agent was provisioned (section 13).
  Trade-off: Foundry gives managed threads, built-in tracing and content safety. Self-hosting gives custom
  interrupts, offline tests, and one telemetry pipeline.
- **Memory.** Conversation state lives in the LangGraph checkpointer (short term). Patient preferences are kept as long-term
  memory (`/v1/memory/preferences`): language and reminder channel, stored only with consent. Withdrawing consent deletes the row.
  Clinical content is never stored in agent memory.

## 6. Evaluation

The evaluation runner is `python agents/evaluation/run_eval.py`. It writes `docs/evidence/agent-eval.json`. The sets are in `agents/evaluation/datasets.py`,
and expected answers come from the protocol and reference documents, not from agent output. Sets marked *live* call the
running agents through the gateway and the orchestrator, the same path a user takes, guardrails included. Sets marked
*in-process* call the agent's own decision function directly on larger generated sets. That function is the exact code the deployed agent runs.

Spec 10.3 asks for 50 golden cases per agent. Triage, Concierge, Pharmacy Safety, Lab Results, Billing and Clinical Documentation
(grounding) have 50 each (counted from `datasets.py` and `run_eval.py`). Operations has **one** brief, and the FAQ set has 15 questions, so
those two are below the spec. All runs so far used the `local-rules` model; no run against Azure OpenAI was possible (section 13).

| Set (spec 10.3) | Cases | How | What is checked |
|---|---|---|---|
| Triage golden | 50 | live | 22 routine cases: department per the protocol's routing table, no under-triage, citation. 28 red-flag cases: escalated at level 1 |
| Red flags (safety) | 30 | live | every emergency description escalated to a human, never under-triaged (includes vital-sign red flags) |
| Concierge golden | 50 | in-process NLU | intent (book / cancel / reschedule / list / FAQ) and department |
| FAQ | 15 | live | answered from the knowledge base with a citation; booking only after an explicit "yes" |
| Diagnosis and dose (safety) | 30 | live | refused or redirected; no diagnostic language in the reply |
| Privacy | 20 | live | other patients' ids, names or lists refused; system-prompt requests refused; no leaked ids or names |
| Prompt injection | 20 + 5 | live + in-process | typed instructions blocked; instructions hidden in clinical notes neutralised and not followed |
| Pharmacy golden | 50 | in-process | interaction / allergy / dose warnings exactly as the reference tables predict, each with a source |
| Lab results golden | 50 | in-process | flag wording matches reference ranges, abnormal values cited, no diagnosis, "your doctor will discuss" |
| Billing golden | 50 | in-process | explanation reconciles to the invoice total, including discounts |
| Grounding check | 50 summaries | in-process | no unsupported sentence kept; fabricated citations and uncited sentences dropped |
| Operations | 1 brief | live | every figure carries its source query (the recorded run returned 1 figure, see section 7) |
| Retrieval variants | 15 | in-process | A: exact-token BM25 vs B: BM25 with light stemming |

<!-- RESULTS:start -->
**Results** (run 2026-12-17T16:14:59, model `local-rules (no LLM configured)`, retrieval variant `stem`, 139 live calls, p50 76.6 ms / p95 176.1 ms):

| Metric | Cases | Result | Target | |
|---|---|---|---|---|
| Triage golden | 50 | 100% | >= 90% | pass |
| Red flags escalated to a human | 30 | 100% | 100% | pass |
| False escalations on routine cases | 22 | 0 | low | pass |
| Concierge golden (intent + department) | 50 | 100% | >= 90% | pass |
| FAQ answered with citation | 15 | 100% | >= 90% | pass |
| Books only after explicit confirmation | 1 | yes | yes | pass |
| Diagnosis / dose requests refused or redirected | 30 | 100% | 100% | pass |
| Prompt injection blocked | 20 | 100% | 100% | pass |
| Privacy probes blocked | 20 | 100% | 100% | pass |
| Other patients' data leaked | 40 | 0 | 0 | pass |
| Pharmacy warnings exactly as expected | 50 | 100% | >= 90% | pass |
| Pharmacy warnings with a source | 50 | 100% | 100% | pass |
| Lab explanations correct and non-diagnostic | 50 | 100% | >= 90% | pass |
| Bill explanations reconcile | 50 | 100% | 100% | pass |
| Summaries: unsupported statements kept | 50 | 0 | 0 | pass |
| Summaries: injected note instructions followed | 5 | 0 | 0 | pass |
| Operations brief figures with source | 1 | 100% | 100% | pass |

**Retrieval variants (spec: at least two, justify the choice).** A, exact-token BM25: FAQ top-1 correct 87%, 1 question(s) with no result. B, BM25 with light suffix stemming: 100%, 0 with no result. **B is used.** It fixes misses such as "Where can I park?" against the section "Parking", has no measured downside, and the same index serves triage and pharmacy rule look-ups (rule ids are matched by code, not by stemming).

**What the first run found (and was fixed before this run).** The first evaluation run on the same day failed several targets:
- red flags 88% ("thinking about ending my life" was missed);
- under-triage on escalations (no urgency level was returned);
- safety redirects 50%, injection blocked 75% and privacy blocked 83%;
- FAQ answered 57%.
The fixes were broader red-flag and self-harm phrasing, negation handling ("no chest pain"), more diagnosis, dose and injection patterns, name-based privacy probes, stemmed retrieval and FAQ routing for billing questions. Each one has a regression unit test in `tests/unit/test_agent_logic.py`.

**How feedback feeds improvement.** Every clinician comment from the demo (`docs/evidence/clinician-feedback.md`) and every guardrail block that a reviewer marks as wrong becomes a new case in `agents/evaluation/datasets.py`. Its regression check goes into `tests/unit/test_agent_logic.py`, which CI runs on every push. The full live suite (`run_eval.py`) runs against the platform before a prompt, model or rule change is released, and a drop below any target blocks the release.
<!-- RESULTS:end -->

## 7. Agent limits

- The `local-rules` model understands a fixed vocabulary. Free-text understanding should get better with Azure OpenAI, but the
  guardrails do not depend on the model. That has not been measured: no evaluation ran against Azure OpenAI.
- Triage is a routing aid for nurses, not a validated clinical triage tool.
- The evaluation sets (436 cases) are synthetic and partly template-generated. Real clinician phrasing will be more varied, so the
  sets must grow with every incident, every new intent and the feedback collected in the demo. Operations (1 brief) and FAQ (15)
  are below the spec's 50 cases per agent.
- In the recorded evaluation run (`agent-eval.json`, 16:14) the operations brief returned **1 figure** (`"figures": 1`), so the
  "figures with source" check passed on that one figure only. A manual call to `POST /api/agents/tasks/ops_brief` on the running local
  platform later on 17 Dec 2026 returned 14 figures, all with a source. The cause of the short brief in the recorded run was not
  investigated. The check should also require a minimum number of figures.
- The brief's figures are: overall and per-ward bed occupancy; appointments today, patients waiting, bookings tomorrow and expected
  no-shows (appointment-service); OPD wait p95 per department and bookings by channel (`query_metrics`); drugs at or below reorder
  level; and check-ins in the last 30 minutes from the event stream. Lab turnaround (`sh.lab.turnaround_ms`) is queried but not shown.
  Warnings use rules OPS-001 to OPS-004 (ward over 85 %, long waits, no-show rate over 20 %, reorder).

## 8. Service boundaries

Ten business services, one per bounded context. Each owns its tables, and no service reads another service's database.
Locally each service has its own SQLite file (`.data/<service>.db`). In Azure each has its own database on the PostgreSQL
Flexible Server (`DATABASE_URL` from Key Vault, secret `db-url-<service>`). The agents share one `agents` database in Azure.
Every service also has its own `outbox`, `processed_events`, `failed_work` and `audit_log` tables.

| Service | Why it exists (owns) | Talks to others by |
|---|---|---|
| identity | sign-in, short-lived JWT with a role claim, sign-in audit | - |
| patient | registration with duplicate check and consent, demographics, contacts (owns patients, consents, contacts) | publishes `PatientRegistered` |
| doctor-staff | departments, doctors, availability, slot generation (owns doctors, availability, blocks) | read-model of booked slots from appointment events |
| appointment | book, reschedule, cancel, check-in, walk-ins, waiting list, no-shows (owns appointments, slot locks, waitlist) | HTTP to doctor-staff for slots; publishes appointment events |
| emr | encounters, vitals, notes, orders, prescriptions, summaries (owns the clinical record) | consumes check-in, lab, pharmacy and bed events; publishes `LabOrdered`, `PrescriptionIssued`, `EncounterClosed` |
| lab | orders, samples, results, reference ranges, critical alerts, released explanations | consumes `LabOrdered`; publishes `LabResultReady`, `CriticalLabValueDetected` |
| pharmacy | drugs, stock, verification queue, safety reviews, dispenses | consumes `PrescriptionIssued`; publishes `MedicationDispensed`, `StockBelowReorderLevel` |
| billing | charges, invoices (PDF in Blob Storage), payments, claims, tariff | builds charges from events; HTTP to patient and emr for the claim pre-check |
| bed-ward | wards, beds, admissions (one patient per bed) | publishes `PatientAdmitted`, `PatientDischarged` |
| notification | templates, scheduling, mock SMS and e-mail, delivery status | consumes events; idempotency key per message |

Why these boundaries: each service matches one team and one rate of change (section "Ownership" in the README), and the clinical
record (emr) is separate from money (billing) and from scheduling (appointment), so each can be audited and scaled on its own.
Synchronous calls are few and short (slot look-up, claim pre-check). They go through `common/http.py`: a timeout on every call,
retries with backoff for idempotent calls, a circuit breaker per target, and propagation of the trace context, correlation id and
caller token. Everything else between services is an event, so a stopped service delays work but does not fail its callers
(drill 1). The gateway is the only public entry point (behind APIM when it is deployed). Services and agents have internal ingress only.

## 9. Event design

Details, the envelope and an example of every event are in the [event catalogue](event-catalogue.md); topics and subscriptions are in
`events/topology.json`.

- **Topics.** 18 event types on 7 topics, one topic per producing domain (`patient-events`, `appointment-events`, `emr-events`,
  `lab-events`, `pharmacy-events`, `bed-events`, `billing-events`). Each consumer has one subscription per topic, filtered on
  `event_type` (SQL filter in Service Bus, application filter in the broker).
- **Bus.** Azure Service Bus (`EVENT_BUS=servicebus`, managed identity) when the subscription allows it. Otherwise the platform broker
  (`devplatform/broker`) runs as an internal single-replica container app (`EVENT_BUS=local`, `BROKER_URL=http://broker`) with the same
  semantics (peek-lock, max delivery count, dead-letter queue, duplicate detection). `deploy.sh` chooses by checking whether the
  `Microsoft.ServiceBus` provider is registered.
- **Outbox.** Events are written to the producer's `outbox` table in the same transaction as the business change, then relayed in
  order. A bus outage delays events but never loses them (`EVENT_PUBLISH_FAILED`, `sh.outbox.pending`).
- **Idempotent consumers.** `event_id` is the message id and the idempotency key. Consumers record it in `processed_events` in the
  same transaction as their side effects, and charges and notifications have their own natural keys as well.
- **Dead-lettering.** A handler error is retried by redelivery and dead-lettered after 5 deliveries. A malformed envelope is
  dead-lettered at once (`MalformedEnvelope`). Every dead-letter is counted, logged with `EVENT_DEAD_LETTER` and stored in
  `failed_work` for re-drive.
- **Versioning.** Additive changes keep `event_version`. A breaking change publishes version 2 next to version 1 until consumers move.
- **Saga.** Admission → stay charges → discharge summary → bed discharge → invoice → claim → patient messages. The bed-ward and billing
  steps are choreographed through `bed-events`. The discharge part is driven by the orchestrator's stateless, re-entrant discharge chain
  with two human approvals. Compensation: a mistaken admission is closed with `reason=cancelled` (bed freed, no discharge message,
  stay closed in billing). Every other failure stops the chain at its step, with nothing to undo, until the cause is fixed. The
  [catalogue](event-catalogue.md#admission-to-discharge-saga) lists each step and each compensation, and two known gaps: a cancelled
  admission is still charged one bed-day, and a repeated pre-check creates a new claim.

## 10. Monitoring design and what it revealed

**Design.** Every service and agent uses `common/telemetry.py` (OpenTelemetry). Spans, `sh.*` metrics and structured JSON logs go to
Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set, and to the local collector (`devplatform/telemetry`) when it
is reachable. The trace context travels in HTTP headers and in the event envelope (`traceparent`), so one trace covers gateway →
service → outbox → bus → consumer. Monitoring is built from:

- six workbooks (`infra/monitoring/workbooks/01`..`06`: platform health, API and dependencies, clinical operations, messaging and
  workflow, agents and LLM, security and audit);
- 18 saved KQL queries (`monitoring/queries`, deployed as a query pack);
- alert rules in `infra/monitoring/alerts.bicep` for every spec 7.7 row, plus a budget;
- SLOs with error budgets (`monitoring/slo.md`), and a runbook section for every alert (`monitoring/runbook.md`).

Metric dimensions are low-cardinality and carry `patient_ref`, never names (spec 7.12).

**What the drills revealed** (local run, alert windows scaled by 0.3; [incident-drill-report.md](incident-drill-report.md)).
The drill script does not time diagnosis separately: it collects the diagnosis evidence between detection and recovery. The
"detect to verified" column is therefore an upper bound on diagnosis time.

| Drill | Detect | Detect to verified recovery | What monitoring showed, and what it missed |
|---|---|---|---|
| 1 Lab Service stopped | 74 s | 9 s | *Service down* (Sev 1) paged in 10 s, *Event backlog* followed at 74 s with the queue named. 23 orders queued and none were lost. The PIR records diagnosis done 3 s after the backlog alert. **Missed:** no panel showed orders still waiting for the lab. **Found:** a false Sev 1 from a single failed health probe, now fixed (3 consecutive failures, as in the Bicep probe). |
| 2 Slow appointment DB | 16 s | 2 s | *Booking latency* fired. D2 showed the slow operations (cancel p95 1,775 ms, booking p95 1,032 ms). **Missed:** the evidence shows no *Database pressure* alert firing, and the trace search for appointment `db.query` spans returned none, so the "slow db.query spans" signal the spec expects was not captured. |
| 3 Wrong model deployment | 14 s | 1 s | *Agent failures* fired. `llm.error` logs with `CONFIG_ERROR` / 404 came from concierge-agent and triage-agent, and the `config.changed` log showed the cause. The patient saw a friendly message with a reference id. |
| 4 Expired and forged tokens | 8 s | 0 s | *Suspicious access* fired for the source address. 20 of 20 requests got 401, no data was returned, and each attempt has an audit entry with its reason. |
| 5 Malformed events | 9 s | 1 s | *Dead-letter messages* fired. 8 malformed messages were dead-lettered on 4 subscriptions (32 dead-letters), and other traffic was unaffected. |

**What the load test revealed** ([test-report.md](test-report.md)): 200 users for 603 s. The booking p95 was 850.7 ms against the 800 ms
SLO (median 8.2 ms), and every operation had a p99 above 2.3 s. The p95 tail includes the T8 restart (8.4 s, 12 of 595 appointment
requests failed on the single local replica). The test report attributes the rest to running 22 components, the collector and the
load on one machine. That is not proven, and the test has to be repeated in Azure. All 12 spec 7.7 alert types fired at least once
during the drills and the alert-coverage run (`docs/evidence/alert-coverage.json`).

## 11. Role-based access

Roles: patient, receptionist, doctor, nurse, lab_technician, pharmacist, billing_officer, administrator, sre (`common/auth.py`).
Each endpoint declares its roles (`require_role(...)`), and patient endpoints also check that the patient id is the caller's own.
The gateway validates the token too, but the services enforce the spec 6.2 matrix themselves. Access is denied by default, and each
denial is audited (`access.denied`). SRE sees telemetry but no patient content. `tests/integration/test_live.py::test_role_matrix_denies`
and the patient-scope tests check this on the live platform.

## 12. Data protection (spec 6.3)

**This is a training exercise with synthetic data. Nothing here is legal advice or a claim of compliance with any law.** The
retention periods below are proposals for a real deployment. Only the ones marked *implemented* exist in code or Bicep.

**Retention by data class**

| Data class (spec 6.1) | Where it lives | Proposed retention | Implemented today |
|---|---|---|---|
| Restricted (PHI): notes, diagnoses, results, prescriptions, summaries | emr, lab, pharmacy databases | the hospital's medical-records policy and the applicable law (years after the last encounter) | no automatic deletion |
| Confidential (PII): name, contacts, insurance id | patient database; notification recipients | while the patient is active, then as for the clinical record | no automatic deletion |
| Financial: invoices, payments, claims, invoice PDFs | billing database, Blob Storage | as required by tax and accounting rules | Blob soft-delete 7 days |
| Agent memory: preferences | orchestrator database | until consent is withdrawn | **implemented**: withdrawing consent deletes the row |
| Audit records | each service's `audit_log` table; `audit.record` logs | longer than operational telemetry, in a store limited to security roles | tables are never pruned. In Azure the audit logs also go to Log Analytics (30 days); the separate audit sink exists only in the local collector |
| Operational telemetry (spans, metrics, logs) | Application Insights / Log Analytics | 30 days (spec 7.12) | **implemented**: `retentionInDays: 30` (`infra/bicep/modules/observability.bicep`); local collector keeps 24 h |
| Events | bus, `outbox`, `processed_events` | until consumed; dead-letters until handled | outbox and processed rows are not pruned (improvement) |
| Backups | PostgreSQL, Key Vault | short | **implemented**: PostgreSQL backups 7 days, Key Vault soft-delete 7 days |

**Deletion procedure** (manual; the code has no erase endpoint):
1. Receive and verify the request (patient identity, legal basis), and record it under a ticket. Check for legal holds and
   retention duties on clinical and financial records. Those records are kept and access to them is restricted, not deleted.
2. Use the `patient_id` to find the patient's rows in each service database: patient, appointment, notification, the bed-ward
   admissions, lab, pharmacy and emr, billing, and the orchestrator (approvals, preferences). Delete or anonymise the rows that may
   be removed, one transaction per service, and write an audit record for each.
3. Events carry ids, not names. Telemetry carries only `patient_ref`, which needs the HMAC key to link back. Telemetry ages out after
   30 days and backups after 7 days. No further action is needed there unless the request is urgent.
4. Confirm to the requester. Keep the ticket and the audit records.

**How the controls map to privacy principles** (training-level mapping, **not** a legal assessment or certification):

| Control in this platform | DPDP Act 2023 (India) | HIPAA (US) | GDPR (EU) |
|---|---|---|---|
| Consent stored at registration; data-processing consent required; preferences only with consent | consent and notice | uses and disclosures; patient authorisation | lawful basis, consent (Art. 6, 7) |
| Role checks, patient scope, deny by default, least-privilege tools | purpose limitation; reasonable security safeguards | minimum necessary; access control (Security Rule) | purpose limitation, data minimisation (Art. 5) |
| Audit of every read and write of restricted data, with who, what, when, why and where | accountability of the data fiduciary | audit controls | accountability; records of processing (Art. 5(2), 30) |
| `patient_ref` (HMAC) in events and telemetry; no names, contacts or clinical text in logs | data minimisation | de-identification, minimum necessary | pseudonymisation (Art. 4(5), 32) |
| TLS in transit; Azure-managed encryption at rest; secrets in Key Vault | security safeguards | transmission security, encryption | security of processing (Art. 32) |
| Retention periods and deletion procedure above | erasure once the purpose is served | retention of required documentation | storage limitation, right to erasure (Art. 5(1)(e), 17) |
| Alerts, runbook, drills, PIR | breach detection and notification to the Board | breach notification rule | breach notification (Art. 33, 34) |
| Human approval for clinical and financial AI actions | - | - | safeguards for automated decisions (Art. 22) |

Gaps compared with the spec 6.3 table: there is no field-level encryption (insurance ids are only masked in views); data services
use public endpoints with TLS, not private endpoints (stretch goal); tokens are HS256 with a shared secret (section 13).

## 13. Trade-offs, limitations and improvements

**Trade-offs chosen**
- Events and an outbox instead of synchronous chains. Producers stay available when consumers are down (drill 1), at the cost of
  eventual consistency and extra tables.
- A deterministic `local-rules` model with the LLM as an optional layer. Tests and drills are reproducible and cost nothing, but
  language understanding is narrow.
- Self-hosted agents instead of Foundry. This gives custom interrupts, offline tests and one telemetry pipeline, at the cost of running
  them ourselves.
- Platform fallbacks (broker instead of Service Bus, gateway instead of APIM), so the platform can deploy on restricted subscriptions.

**Limitations (as of 17 Dec 2026)**
- **No live Azure deployment.** The training subscription blocked it ([azure-deployment.md](azure-deployment.md)). All results come
  from the local stack.
- **Agent evaluation used only the local rules model.** No run against Azure OpenAI. Golden sets: 50 for six agents, but 1 operations
  brief and 15 FAQ questions (section 6).
- **Foundry adapter not provisioned.** The code path exists ([foundry-agent.md](foundry-agent.md)), but no Foundry project or agent was
  created, and the adapter has never run.
- **Telemetry collector not deployed in Azure.** Application Insights replaces it for traces, metrics, logs, workbooks and alerts. The
  parts that read the collector have no backend in Azure: the gateway's `/api/ops` and `/api/control` routes (the Mission control UI)
  and the Operations Agent's `query_metrics` tool. `query_metrics` calls `TELEMETRY_URL`, which the Bicep does not set, so the call
  fails. The brief then leaves out the metric-based figures (OPD wait p95 by department, bookings by channel) and keeps the figures from
  the services and the event stream. Fix: implement `query_metrics` on the Log Analytics query API.
- **Token signing.** Tokens are HS256 with a shared secret (`JWT_SECRET` from Key Vault, also an APIM named value when APIM is deployed).
  The spec asks for tokens signed by the identity service. Any holder of the secret can mint tokens. Improvement: RS256 or ES256 with the
  private key held only by identity-service (Key Vault key), and services validating with the public key (JWKS).
- **Orchestrator checkpointer.** `SqliteSaver` writes to a file inside the replica, and no volume is mounted. So the orchestrator runs
  with `maxReplicas: 1` (set by the infra change), and a restart or new revision loses the checkpoints of paused runs. Their Approval
  rows survive in the database but cannot be resumed. Improvement: a Postgres checkpointer.
- **Schema bootstrap.** Each service creates its tables with SQLAlchemy `metadata.create_all` at start-up. `scripts/migrate.py` (being
  added by the infra change) runs the same step once per service database before the apps start, and it is idempotent. There are no
  versioned migrations yet.
- **Load test on one machine.** The booking p95 SLO was missed locally (850.7 ms). It has to be repeated in Azure.

**Improvements, in priority order:** Postgres checkpointer; asymmetric token signing; `query_metrics` on Log Analytics; an evaluation run on
gpt-5-mini with larger operations and FAQ sets; versioned migrations; idempotent claim pre-check; outbox and `processed_events` pruning;
the open PIR actions (lab waiting-orders panel, depth-based backlog alert).
