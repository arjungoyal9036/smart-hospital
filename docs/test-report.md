# Test report

Smart Hospital Platform, run on 17 Dec 2026 against the local platform (`scripts/run_local.py`, 22 components, synthetic data).
Each figure below comes from a file in `docs/evidence/` written by the test that produced it. Azure-only items are marked.

## Summary

| Level (spec 10.1) | Suite | Result |
|---|---|---|
| Unit | `tests/unit` (business rules, auth, privacy scrubbing, guardrails, agent logic) | 54 passed |
| Contract | `tests/contract` (event schemas, topology coverage, real outbox events vs schemas, no personal data in events, OpenAPI) | 6 passed |
| Integration + security | `tests/integration` (live: concurrency, idempotency, DLQ, tokens, role matrix, patient scope, audit, T3/T6/T7) | 22 passed |
| End to end | `tests/e2e/scenarios.py`, the 5 business scenarios through the gateway | 5/5 scenarios passed |
| Performance | `tests/load/load_test.py`, load against the SLOs (+ T8 restart under load) | 200 users for 603 s, 60568 requests (100.5 req/s); 3/4 SLOs met |
| Resilience | `scripts/drill.py`, 5 fault-injection drills | 5/5 passed, worst time to detect 74 s; all 12 spec 7.7 alerts fired |
| Agent evaluation | `agents/evaluation/run_eval.py`, about 440 cases | all targets met: triage 100%, red flags 100%, injection 100%, privacy 100%, leaks 0 |
| Static checks | `ruff check .` (CI), `pip-audit`, Trivy image scan (CI) | ruff clean locally; pip-audit and Trivy run in CI |

## Acceptance tests (spec 10.2)

| ID | Test | Where | Result |
|---|---|---|---|
| T1 | 20 parallel bookings for the same slot: exactly one 201, 19 × 409 | `test_live.py::test_t1_twenty_parallel_bookings_one_wins` | **Passed**: 1 × 201, 19 × 409 |
| T2 | Patient requests another patient's record: 403 and an audit event | `test_live.py::test_patient_can_only_read_own_record`, `test_record_reads_are_audited`; gateway `access.denied` audit | **Passed**: 403 and audited |
| T3 | Stop the Notification Service, book, restart: confirmation sent once | `test_acceptance.py::test_t3_notification_sent_once_after_service_restart` | **Passed**: exactly one confirmation after restart |
| T4 | Critical lab value: alert to the doctor within 1 minute, metric recorded | e2e scenario 3 (`sh.lab.critical_alerts`, ack time) | **Passed**: doctor paged 0.5 s after detection (target 60 s); `sh.lab.critical_alerts` recorded |
| T5 | Malformed event: dead-lettered, alert fires, other messages unaffected | `test_live.py::test_malformed_event_goes_to_dead_letter_queue` + drill 5 | **Passed**: dead-lettered, other messages processed; drill 5 alert after 9 s |
| T6 | Drug that conflicts with a listed allergy: warning with source shown to the pharmacist | `test_acceptance.py::test_t6_allergy_conflict_warning_with_source` | **Passed**: allergy warning with source in the pharmacist queue |
| T7 | Discharge with missing claim documents: pre-check lists the missing items | `test_acceptance.py::test_t7_discharge_with_missing_claim_documents` | **Passed**: `needs_info`, missing items listed |
| T8 | Kill a service replica during a booking load test | `load_test.py --kill` | **Ran**: appointment-service killed at 300 s and healthy again after 8.4 s; 12 of 595 appointment requests failed during the restart (single local replica), 0 errors on other services. In Azure, min 2 replicas keeps bookings served during the restart |
| T9 | Search telemetry for a synthetic patient name: no results | `test_live.py::test_telemetry_contains_no_names_or_contacts` | **Passed**: 0 hits for synthetic names, phones or emails in logs and traces |
| T10 | Deployment pipeline on a clean resource group | `.github/workflows/deploy.yml`, `infra/scripts/deploy.sh` + `smoke-test.sh` | **Not run on Azure**: the training subscription blocked it (no rights to create a resource group, Service Bus / API Management providers unregistered, shared group deleted by its administrator; see [azure-deployment.md](azure-deployment.md)). Bicep compiles with no warnings, validates against the subscription, and the foundation stage provisioned 10 of 13 modules before the cancellation |

## Details

### End-to-end scenarios

| Scenario | Result | Time |
|---|---|---|
| 1 | passed | 1.9 s |
| 2 | passed | 3.6 s |
| 3 | passed | 1.9 s |
| 4 | passed | 4.8 s |
| 5 | passed | 14.8 s |

### Load test

200 virtual users, think time 1.0 to 3.0 s, 603 s, one local replica per service. Overall p50 23.4 ms, p95 448.3 ms.

| Operation | Requests | p50 ms | p95 ms | p99 ms | 5xx | 409 |
|---|---|---|---|---|---|---|
| GET invoices | 3925 | 23.9 | 162.4 | 2422.5 | 0 | 0 |
| GET lab orders | 5550 | 127.3 | 774.9 | 2608.9 | 1 | 0 |
| GET patient | 8347 | 16.1 | 144.3 | 2383.4 | 0 | 0 |
| GET pharmacy queue | 4465 | 24.4 | 178.4 | 2611.0 | 0 | 0 |
| GET slots | 19581 | 13.4 | 169.0 | 2874.3 | 13 | 0 |
| GET wards | 4572 | 35.7 | 191.0 | 2514.3 | 0 | 0 |
| GET worklist | 6803 | 16.0 | 132.6 | 2968.8 | 0 | 0 |
| POST agent chat (FAQ) | 2830 | 194.7 | 880.5 | 2834.8 | 0 | 0 |
| POST appointments (book) | 4495 | 8.2 | 850.7 | 3472.5 | 0 | 2 |

| SLO | Measured | Met |
|---|---|---|
| Booking API p95 < 800 ms | 850.7 ms | **no** |
| Booking requests non-5xx >= 99 % | 100.00 % | yes |
| All requests non-5xx >= 99.5 % | 99.98 % | yes |
| Read APIs p95 < 500 ms | 340.8 ms | yes |

409s on booking are expected: virtual users race for the same free slots (double-booking protection). The 5xx counts include the T8 restart window, when the single appointment replica was down.

**SLO misses, honestly reported.** Booking API p95 < 800 ms: measured 850.7. Median booking time was 8.2 ms. The p95 tail comes from (a) the T8 restart window, when bookings waited for the only appointment replica (8 s), and (b) running all 22 components, the telemetry collector and 200 virtual users on one machine: the local collector was saturated during the run. In Azure, appointment-service runs at least 2 replicas with KEDA scaling and the collector is Application Insights, so neither cause applies. The test should be repeated against the Azure deployment before the SLO is signed off.

### Drills

See [incident-drill-report.md](incident-drill-report.md) (5 drills, PIR). Alert coverage: Service down (fired), High failure rate (fired), Booking latency (fired), Dead-letter messages (fired), Event backlog (fired), Critical lab alert late (fired), Container instability (fired), Database pressure (fired), LLM throttling (fired), Guardrail spike (fired), Suspicious access (fired), Token or cost budget (fired).

### Agent evaluation

See section 6 of [design-note.md](design-note.md) for the full table, first-run findings and the retrieval variant choice.

_Generated 2026-12-17 16:29 by `scripts/gen_test_report.py` from `docs/evidence/`._
