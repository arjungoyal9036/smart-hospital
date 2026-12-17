# API reference

OpenAPI 3 documents exported from the running code by `scripts/export_openapi.py`.
Every business API is versioned under `/v1`; the gateway (APIM in Azure) exposes them as `/api/<api>/...`.

| Component | Title | Version | Paths | File |
|---|---|---|---|---|
| gateway | Smart Hospital API Gateway | 1.0.0 | 5 | [gateway.openapi.json](gateway.openapi.json) |
| identity-service | Identity and Access Service | 1.0.0 | 8 | [identity-service.openapi.json](identity-service.openapi.json) |
| patient-service | Patient Service | 1.0.0 | 8 | [patient-service.openapi.json](patient-service.openapi.json) |
| doctor-staff-service | Doctor and Staff Service | 1.0.0 | 11 | [doctor-staff-service.openapi.json](doctor-staff-service.openapi.json) |
| appointment-service | Appointment Service | 1.0.0 | 15 | [appointment-service.openapi.json](appointment-service.openapi.json) |
| emr-service | Clinical Records (EMR) Service | 1.0.0 | 23 | [emr-service.openapi.json](emr-service.openapi.json) |
| lab-service | Lab Service | 1.0.0 | 18 | [lab-service.openapi.json](lab-service.openapi.json) |
| pharmacy-service | Pharmacy and Inventory Service | 1.0.0 | 13 | [pharmacy-service.openapi.json](pharmacy-service.openapi.json) |
| billing-service | Billing and Insurance Service | 1.0.0 | 13 | [billing-service.openapi.json](billing-service.openapi.json) |
| bed-ward-service | Bed and Ward Service | 1.0.0 | 10 | [bed-ward-service.openapi.json](bed-ward-service.openapi.json) |
| notification-service | Notification Service | 1.0.0 | 9 | [notification-service.openapi.json](notification-service.openapi.json) |
| mcp-servers | MCP tool servers | 1.0.0 | 4 | [mcp-servers.openapi.json](mcp-servers.openapi.json) |
| orchestrator-agent | Orchestrator Agent | 1.0.0 | 11 | [orchestrator-agent.openapi.json](orchestrator-agent.openapi.json) |
| concierge-agent | concierge agent | 1.0.0 | 6 | [concierge-agent.openapi.json](concierge-agent.openapi.json) |
| triage-agent | triage agent | 1.0.0 | 6 | [triage-agent.openapi.json](triage-agent.openapi.json) |
| clinical-docs-agent | clinical_docs agent | 1.0.0 | 6 | [clinical-docs-agent.openapi.json](clinical-docs-agent.openapi.json) |
| lab-results-agent | lab_results agent | 1.0.0 | 7 | [lab-results-agent.openapi.json](lab-results-agent.openapi.json) |
| pharmacy-safety-agent | pharmacy_safety agent | 1.0.0 | 7 | [pharmacy-safety-agent.openapi.json](pharmacy-safety-agent.openapi.json) |
| billing-insurance-agent | billing_insurance agent | 1.0.0 | 6 | [billing-insurance-agent.openapi.json](billing-insurance-agent.openapi.json) |
| operations-agent | operations agent | 1.0.0 | 7 | [operations-agent.openapi.json](operations-agent.openapi.json) |
