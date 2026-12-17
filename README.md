# CityCare Smart Hospital Platform

Microservices, AI agents, monitoring and observability for a multi-specialty hospital, built for **Microsoft Azure**
(Container Apps, API Management, Service Bus, PostgreSQL Flexible Server, Key Vault, Azure OpenAI, AI Search,
AI Foundry Agent Service, Application Insights / Log Analytics). It also runs end to end on one laptop with no cloud
resources. **All data is synthetic.** The agents give decision support only: every clinical or financial action
needs a person's approval.

![Patient assistant](docs/screenshots/patient-assistant.png)

## Quick start (local, about 1 minute)

```bash
python -m venv .venv && .venv/Scripts/activate        # Windows (Linux/macOS: source .venv/bin/activate)
pip install -r requirements-dev.txt
python scripts/run_local.py --reset                   # 22 components, fresh synthetic data
# open http://localhost:8000  - every demo user's password is CityCare@2026
python scripts/demo_activity.py                       # optional: a busy morning of activity for the demo
```

| User | Role | What they see |
|---|---|---|
| `patient` | Patient (P-1001) | assistant chat, appointments, results, bills (explain / PDF), inbox, preferences |
| `reception` | Receptionist | front desk: registration, booking, check-in, walk-ins |
| `nurse` | Nurse | triage with the Triage Agent, bed board, encounters |
| `doctor` | Doctor (D-01) | worklist, encounter sheet, AI drafts, critical results, approvals, inpatients |
| `lab` / `pharmacist` / `billing` | Department staff | lab orders, pharmacy queue with safety reviews, invoices and claims |
| `admin` | Administrator | operations brief, clinical dashboard, agent registry |
| `sre` | Site reliability | **Mission control**: 6 dashboards, traces, app map, logs, alerts, SLOs, chaos controls |

Docker alternative: `docker compose up --build` (PostgreSQL, OTel collector and all images; see `docker-compose.yml`).

## Architecture

```
 Browser (web UI)                  Azure: APIM  ->  gateway (Container App, only external ingress)
      |                                                   |
      v                                                   v
 gateway :8000 (APIM stand-in) -- JWT, throttling, correlation id, /api/<api>/... routing
      |
      +-- 10 business services (FastAPI, database per service, outbox -> Service Bus topics)
      |     identity, patient, doctor-staff, appointment, emr, lab, pharmacy, billing, bed-ward, notification
      |
      +-- orchestrator-agent (LangGraph: guard -> route -> A2A call -> guard -> human approval -> execute -> audit)
            |-- concierge, triage, clinical-docs, lab-results, pharmacy-safety, billing-insurance, operations (A2A)
            '-- mcp-servers (MCP tools wrapping the business APIs, per-agent allow-lists)

 Events: 18 event types on 7 topics (events/topology.json), at-least-once, idempotent consumers, DLQ after 5 tries.
 Telemetry: OpenTelemetry traces + metrics + structured logs -> Application Insights (local: devplatform/telemetry).
```

| Local component | Azure service it stands in for |
|---|---|
| `gateway` | API Management (policies in `infra/apim`) in front of the gateway Container App |
| `devplatform/broker` | Azure Service Bus (topics, subscriptions with filters, peek-lock, DLQ) |
| `devplatform/telemetry` | Application Insights + Log Analytics + alert rules + action group |
| `devplatform/supervisor` | Container Apps (revisions, restarts, scale, health probes) |
| SQLite per service | Azure Database for PostgreSQL Flexible Server, one database per service (`DATABASE_URL`) |
| `local-rules` model + BM25 RAG | Azure OpenAI (`AOAI_*`) + Azure AI Search (`agents/rag/ingest_azure.py`) |

## Repository map

| Path | Contents |
|---|---|
| `services/<name>/` | business services, each with `README.md`, `Dockerfile`, tests |
| `agents/<name>/` | agents, guardrails, RAG, MCP servers, shared LLM client, `evaluation/` |
| `gateway/`, `frontend/` | API gateway and the web UI (CityCare workspace design, see [frontend/README.md](frontend/README.md)) |
| `common/` | shared library: config, auth, db, outbox/consumer, telemetry, privacy scrubbing |
| `events/` | topology and JSON Schemas for every event ([catalogue](docs/event-catalogue.md)) |
| `data/` | synthetic data generator, seed files, knowledge base ([sources](data/knowledge_base/SOURCES.md)) |
| `infra/` | Bicep (all Azure resources), APIM policies, deploy / smoke / destroy scripts, workbooks, alerts |
| `monitoring/` | SLOs, KQL query pack, runbook, error catalogue |
| `ci/github-workflows/` (GitHub Actions workflows; see its README) | CI (lint, tests, pip-audit, image build + Trivy scan) and CD (deploy to Azure + smoke test) |
| `tests/` | unit, contract, integration (live), end-to-end scenarios, load |
| `scripts/` | run_local, demo activity, incident drills, screenshots, OpenAPI / schema / README generators |
| `docs/` | submission documents (below) |

## Submission pack (spec 12.1)

| Item | Where |
|---|---|
| Repository, README, README per service | this file; `services/*/README.md`, `agents/*/README.md`, `gateway/README.md` |
| Images, infrastructure scripts, CI/CD | `*/Dockerfile`, `docker-compose.yml`, `infra/bicep`, `infra/scripts`, `.github/workflows` |
| OpenAPI for all services | [docs/api](docs/api/README.md) (20 documents) |
| Event catalogue with schemas | [docs/event-catalogue.md](docs/event-catalogue.md), `events/schemas/*.schema.json` |
| Synthetic data scripts, KB source list | `data/generate_synthetic.py`, [data/knowledge_base/SOURCES.md](data/knowledge_base/SOURCES.md) |
| Agent design note (tools, autonomy, guardrails, evaluation) | [docs/design-note.md](docs/design-note.md), [docs/evidence/agent-eval.json](docs/evidence/agent-eval.json) |
| Monitoring pack: 6 dashboards, queries, alerts, runbook, error catalogue | `infra/monitoring/workbooks/*.json`, `monitoring/queries/*.kql`, `infra/monitoring/alerts.bicep`, [runbook](monitoring/runbook.md), [error catalogue](monitoring/error_catalogue.md), [SLOs](monitoring/slo.md), `docs/screenshots/sre-*.png` |
| Incident drill report (5 scenarios + PIR) | [docs/incident-drill-report.md](docs/incident-drill-report.md), `docs/evidence/drill-*.json`, all 12 alerts fired: `docs/evidence/alert-coverage.json` |
| Test report (unit to agent evaluation, load vs SLOs) | [docs/test-report.md](docs/test-report.md), `docs/evidence/*.json` |
| Demo | [docs/demo-script.md](docs/demo-script.md), `docs/screenshots/` |

**Screenshots document:** [docs/screenshots.md](docs/screenshots.md) · **Repository:** https://github.com/arjungoyal9036/smart-hospital

## Deploying to Azure

```bash
az login
./infra/scripts/deploy.sh            # resource group, Bicep, images to ACR, Container Apps, APIM, alerts, smoke test
./infra/scripts/smoke-test.sh        # re-run the smoke test against APIM
./infra/scripts/destroy.sh           # delete everything (cost control; refuses shared groups)
```
If the subscription lacks the Service Bus or API Management resource providers, `deploy.sh` switches automatically to
the platform broker (as a container app) and the gateway as the entry point. **Status of the live deployment on the
training subscription, and what blocked it:** [docs/azure-deployment.md](docs/azure-deployment.md).
Secrets (JWT key, database passwords, Azure OpenAI key) live in Key Vault and reach the apps through managed identities.
Set `AOAI_ENDPOINT` / `CHAT_DEPLOYMENT` to switch the agents from the local rules model to Azure OpenAI (the Bicep deploys gpt-5-mini).

## Tests

```bash
pytest tests/unit tests/contract                 # no platform needed (CI)
pytest tests/integration                         # needs the platform running
python tests/e2e/scenarios.py                    # the 5 business scenarios end to end
python agents/evaluation/run_eval.py             # agent evaluation -> docs/evidence/agent-eval.json
python tests/load/load_test.py --users 30 --seconds 90
python scripts/drill.py all                      # 5 incident drills (inject, detect, diagnose, recover, verify)
python scripts/alert_coverage.py                 # fire the remaining 7.7 alerts -> docs/evidence/alert-coverage.json
```

## Ownership

| Team | Components |
|---|---|
| Platform | identity, notification, gateway, devplatform, infra, CI/CD, monitoring |
| Front desk | patient, doctor-staff, appointment |
| Clinical | emr, bed-ward |
| Diagnostics | lab |
| Pharmacy | pharmacy |
| Finance | billing |
| AI | orchestrator and all agents, mcp-servers, guardrails, RAG, evaluation |
