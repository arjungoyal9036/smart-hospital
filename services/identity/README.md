# identity-service

Login, JWT issue/verify, roles and the role matrix; audit of every sign-in and denial.

| | |
|---|---|
| Owner | Platform team |
| Local port | 8001 |
| Data owned | users, roles, login audit |
| Entry point | `services.identity.app.main:app` |
| Image | `services/identity/Dockerfile` (build context: repository root) |
| API document | [docs/api/identity-service.openapi.json](../../docs/api/identity-service.openapi.json) |

**Notes:** Issues 30-minute HS256 JWTs (Key Vault secret in Azure); lockout after 5 failed logins.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| POST | `/v1/auth/login` | Login |
| GET | `/v1/auth/me` | Me |
| GET | `/v1/roles` | Roles |
| POST | `/v1/users/patient` | Create Patient User |
| GET | `/v1/auth/audit` | Sign In Audit |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn services.identity.app.main:app --port 8001
curl localhost:8001/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
