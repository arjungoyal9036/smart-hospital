# mcp-servers

Model Context Protocol tool servers (JSON-RPC at `/mcp/<server>`) wrapping the business APIs with per-agent allow-lists.

| | |
|---|---|
| Owner | AI team |
| Local port | 8030 |
| Data owned | none (calls services) |
| Entry point | `agents.mcp_servers.main:app` |
| Image | `agents/mcp_servers/Dockerfile` (build context: repository root) |
| API document | [docs/api/mcp-servers.openapi.json](../../docs/api/mcp-servers.openapi.json) |

**Notes:** Every tool call is audited with agent, tool and patient_ref.

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/ready` | Ready |
| POST | `/admin/chaos` | Chaos |
| POST | `/mcp/{server}` | Mcp |

## Run and test

```bash
# whole platform (recommended): python scripts/run_local.py
uvicorn agents.mcp_servers.main:app --port 8030
curl localhost:8030/health
pytest tests/unit tests/contract   # from the repository root
```

## Telemetry

OpenTelemetry traces, metrics and structured logs (`common/telemetry.py`), exported to Application Insights when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Logs carry `correlation_id`, `trace_id` and `patient_ref` only - never names, contacts or clinical text.
