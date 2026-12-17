# API Management: one API per service

Azure API Management (Consumption tier) is the public front door. Requests flow
**client -> APIM -> `gateway` container app (only external ingress) -> internal service / agent**.
Everything is created by `infra/bicep/modules/apim.bicep` and `apim-apis.bicep`, and the policy in
`infra/apim/policies/global.xml` applies to all APIs.

| APIM API | Public URL prefix | Backend (gateway) path | Internal target |
|---|---|---|---|
| identity | `https://<apim>.azure-api.net/identity/...` | `/api/identity/*` | identity-service `/v1/auth/*`, `/v1/roles` |
| patient | `/patient/...` | `/api/patient/*` | patient-service `/v1/patients/*` |
| doctor-staff | `/doctor-staff/...` | `/api/doctor-staff/*` | doctor-staff-service `/v1/doctors/*`, `/v1/departments` |
| appointment | `/appointment/...` | `/api/appointment/*` | appointment-service `/v1/appointments/*`, `/v1/slots`, `/v1/walkins` |
| emr | `/emr/...` | `/api/emr/*` | emr-service `/v1/encounters/*`, `/v1/prescriptions`, `/v1/summaries` |
| lab | `/lab/...` | `/api/lab/*` | lab-service `/v1/lab/*` |
| pharmacy | `/pharmacy/...` | `/api/pharmacy/*` | pharmacy-service `/v1/pharmacy/*`, `/v1/dispense`, `/v1/stock` |
| billing | `/billing/...` | `/api/billing/*` | billing-service `/v1/invoices/*`, `/v1/claims/*`, `/v1/charges` |
| bed-ward | `/bed-ward/...` | `/api/bed-ward/*` | bed-ward-service `/v1/wards`, `/v1/admissions/*`, `/v1/beds/*` |
| notification | `/notification/...` | `/api/notification/*` | notification-service `/v1/notifications/*`, `/v1/inbox` |
| agents | `/agents/...` | `/api/agents/*` | orchestrator-agent `/v1/chat`, `/v1/tasks/*`, `/v1/approvals/*` (A2A to the others) |
| app | `/app/` | `/` (static web UI, `/health`) | gateway itself |

APIM removes the API prefix and forwards to the gateway's `/api/<api>` route, which maps to the service's
`/v1/...` paths: `GET https://<apim>/appointment/slots?department=cardiology` -> gateway
`GET /api/appointment/slots` -> appointment-service `GET /v1/slots`. The web UI is published as the `app` API
(`https://<apim>/app/`) and calls the APIs with the same per-API prefixes. Each API has wildcard operations (`GET|POST|PUT|PATCH|DELETE /*`),
so new endpoints need no APIM change. The service's OpenAPI document (`services/<svc>/openapi.json`)
can be imported into the API with `az apim api import --specification-format OpenApiJson` to get
typed operations and a developer-portal entry.

## Why one API per service
- **Ownership and versioning**: each team versions its own API (`/v1`, later `/v2` as an APIM version set)
  without touching the others.
- **Per-API policies**: tighter limits can be added on one API, for example a lower rate limit on `agents`
  because LLM calls are expensive, or a larger body limit on `lab` result uploads.
- **Per-API telemetry**: APIM request logs in Application Insights are grouped by API, so failures can be
  attributed to a service before the request reaches the gateway.

## Global policy (`policies/global.xml`)
| Concern | Policy |
|---|---|
| JWT validation | `validate-jwt`, HS256 key from named value `jwt-signing-key-b64` (Key Vault reference read by the APIM managed identity), issuer `citycare-identity`, audience `smart-hospital`, `exp` required, `role` claim required. Returns 401 (`AUTH_INVALID`). |
| Anonymous routes | `POST /identity/auth/login`, any `/health`, `/app/*` (UI, and `/app/synthetic/search-slots`: the gateway's anonymous readiness check of appointment-service + doctor-staff-service used by the `sh-webtest-search-slots` availability test), `GET /doctor-staff/departments`, CORS pre-flight. Slot search (`/appointment/slots`) requires a JWT. |
| Rate limiting | `rate-limit-by-key`: 120 calls/min per client IP (before auth, which also protects login), 60 calls/min per user (`sub`) after auth. Returns 429. |
| Request size | `Content-Length` above 1 MB is rejected with 413 and a `VALIDATION_ERROR` body. |
| Correlation id | `x-correlation-id` is kept if the client sent it, otherwise minted as `c-<12 hex>`. It is forwarded to the gateway and echoed in the response, including errors. |
| CORS | Origin from named value `cors-origin`. Allows `Authorization`, `Content-Type` and `x-correlation-id`, and exposes `x-correlation-id`. |
| Logging | APIM diagnostics send every request to Application Insights (W3C trace context, client IP), so 401s rejected at the edge still feed the `sh-suspicious-access-burst` alert. |

The gateway and every service validate the token and role again (defence in depth, spec 4.4).

## Blocking an abusive source (incident drill 4)
Add an `ip-filter` to the top of `<inbound>` in `global.xml` and redeploy (`deploy.sh --full`),
or apply it as a hot fix in the portal (APIM > APIs > All APIs > Policies):
```xml
<ip-filter action="forbid"><address>203.0.113.10</address></ip-filter>
```
