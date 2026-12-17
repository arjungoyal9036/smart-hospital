"""API gateway (local stand-in for Azure API Management; in Azure, APIM applies the same policies in
infra/apim/policies/global.xml in front of this container).

* single public entry point: /api/<service>/<path>  ->  <service>/v1/<path>
* JWT validation (signature, expiry, audience, issuer) before routing; 401 audited and counted
* rate limiting per caller (token bucket) and request-size limit
* correlation id + W3C trace context forwarded; gateway.request span with route, status, role
* serves the web front end (frontend/) at /
"""
from __future__ import annotations

import time
from collections import defaultdict
from pathlib import Path

import httpx
import jwt
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from common import telemetry
from common.auth import decode
from common.config import env, url_for
from common.context import get_correlation_id
from common.errors import error_body
from common.logging import log
from common.service import create_service

SERVICE = "gateway"
ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
RATE_PER_MIN = int(env("GATEWAY_RATE_PER_MIN", "600"))
MAX_BODY = 1_000_000

ROUTES = {  # public api name -> component
    "identity": "identity-service", "patient": "patient-service", "doctor-staff": "doctor-staff-service",
    "appointment": "appointment-service", "emr": "emr-service", "lab": "lab-service", "pharmacy": "pharmacy-service",
    "billing": "billing-service", "bed-ward": "bed-ward-service", "notification": "notification-service",
    "agents": "orchestrator-agent", "ops": "telemetry", "control": "supervisor",
}
ANONYMOUS = {("identity", "auth/login"), ("doctor-staff", "departments")}
OPS_ROLES = {"sre", "administrator", "service"}

app = create_service(SERVICE, title="Smart Hospital API Gateway", description="Routing, JWT validation, throttling.")
client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=2.0), limits=httpx.Limits(max_connections=500))
buckets: dict[str, list[float]] = defaultdict(lambda: [RATE_PER_MIN, time.time()])
BLOCKED: dict[str, float] = {}  # source -> blocked until (epoch s). Azure: APIM <ip-filter action="forbid"> policy.


def _source(request) -> str:
    """Client address: first X-Forwarded-For hop (set by APIM / the ingress) or the socket peer."""
    xff = request.headers.get("x-forwarded-for", "")
    return xff.split(",")[0].strip() or (request.client.host if request.client else "unknown")


def _ops_caller(request):
    try:
        claims = decode(request.headers.get("authorization", "").split(" ", 1)[1])
    except Exception:
        return None
    return claims if claims.get("role") in ("sre", "administrator") else None


@app.get("/admin/blocklist", tags=["admin"])
def list_blocked(request: Request):
    if not _ops_caller(request):
        return JSONResponse(error_body("AUTH_FORBIDDEN", "sre or administrator only"), status_code=403)
    now = time.time()
    return [{"source": k, "blocked_for_s": round(v - now)} for k, v in BLOCKED.items() if v > now]


@app.post("/admin/blocklist", tags=["admin"])
async def block_source(request: Request):
    """Incident response (drill 4): block a client address for N minutes (default 60)."""
    who = _ops_caller(request)
    if not who:
        return JSONResponse(error_body("AUTH_FORBIDDEN", "sre or administrator only"), status_code=403)
    body = await request.json()
    BLOCKED[body["source"]] = time.time() + 60 * float(body.get("minutes", 60))
    log("gateway.source_blocked", "WARNING", audit=True, source=body["source"], user_role=who.get("role"))
    telemetry.emit_audit({"action": "source.blocked", "source": body["source"], "user_role": who.get("role"), "service": SERVICE, "ts": time.time()})
    return {"blocked": body["source"], "minutes": float(body.get("minutes", 60))}


@app.delete("/admin/blocklist/{source}", tags=["admin"])
def unblock_source(source: str, request: Request):
    if not _ops_caller(request):
        return JSONResponse(error_body("AUTH_FORBIDDEN", "sre or administrator only"), status_code=403)
    BLOCKED.pop(source, None)
    return {"unblocked": source}


def _rate_ok(key: str) -> bool:
    tokens, last = buckets[key]
    now = time.time()
    tokens = min(RATE_PER_MIN, tokens + (now - last) * RATE_PER_MIN / 60)
    if tokens < 1:
        buckets[key] = [tokens, now]
        return False
    buckets[key] = [tokens - 1, now]
    return True


def _target_path(api: str, rest: str) -> str:
    if rest.startswith("admin/"):
        return "/" + rest
    if api == "lab" and not rest.startswith("lab/"):
        rest = "lab/" + rest
    if api == "pharmacy" and rest.split("/")[0] in ("queue", "prescriptions", "drugs"):
        rest = "pharmacy/" + rest
    if api == "ops":
        return "/api/" + rest
    if api == "control":
        return "/" + rest
    return "/v1/" + rest


def _deny(request, status, code, reason, role=None):
    src = _source(request)
    telemetry.counter("sh.auth.failures", reason=reason, service=SERVICE)
    log("access.denied", "WARNING", audit=True, error_code=code, reason=reason, user_role=role, status=status,
        operation=f"{request.method} {request.url.path}", source=src)
    telemetry.emit_audit({"action": "access.denied", "reason": reason, "user_role": role, "status": status, "service": SERVICE,
                          "resource": request.url.path, "source": src, "ts": time.time()})
    return JSONResponse(error_body(code, "Not authenticated" if status == 401 else "Forbidden"), status_code=status)


@app.api_route("/api/{api}/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"], include_in_schema=False)
async def proxy(api: str, rest: str, request: Request):
    if api not in ROUTES:
        return JSONResponse(error_body("NOT_FOUND", "unknown api"), status_code=404)
    role = None
    src = _source(request)
    if BLOCKED.get(src, 0) > time.time():
        telemetry.counter("sh.gateway.blocked", api=api)
        log("gateway.blocked_source", "WARNING", error_code="SOURCE_BLOCKED", source=src)
        return JSONResponse(error_body("SOURCE_BLOCKED", "This client address is blocked"), status_code=403)
    with telemetry.span("gateway.request", route=f"/api/{api}", method=request.method) as sp:
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            sp.set_attribute("status", 413)
            return JSONResponse(error_body("VALIDATION_ERROR", "request too large"), status_code=413)
        authz = request.headers.get("authorization", "")
        claims = None
        if (api, rest) not in ANONYMOUS:
            if not authz.lower().startswith("bearer "):
                sp.set_attribute("status", 401)
                return _deny(request, 401, "AUTH_INVALID", "missing_token")
            try:
                claims = decode(authz.split(" ", 1)[1])
            except jwt.ExpiredSignatureError:
                sp.set_attribute("status", 401)
                return _deny(request, 401, "AUTH_INVALID", "expired_token")
            except jwt.InvalidTokenError:
                sp.set_attribute("status", 401)
                log("auth.token_invalid", "WARNING", audit=True, error_code="AUTH_INVALID")
                return _deny(request, 401, "AUTH_INVALID", "invalid_token")
            role = claims.get("role")
            sp.set_attribute("role", role or "")
            if api in ("ops", "control") and role not in OPS_ROLES:
                sp.set_attribute("status", 403)
                return _deny(request, 403, "AUTH_FORBIDDEN", "ops_role_required", role)
            if api == "control" and role not in ("sre", "administrator"):
                return _deny(request, 403, "AUTH_FORBIDDEN", "ops_role_required", role)
        key = (claims or {}).get("sub") or src
        if not _rate_ok(key):
            telemetry.counter("sh.gateway.throttled", api=api)
            log("gateway.throttled", "WARNING", error_code="RATE_LIMITED", user_role=role)
            sp.set_attribute("status", 429)
            return JSONResponse(error_body("RATE_LIMITED", "Too many requests"), status_code=429,
                                headers={"retry-after": "5"})
        headers = {k: v for k, v in request.headers.items()
                   if k.lower() in ("authorization", "content-type", "accept", "x-agent-name", "x-synthetic")}
        headers["x-correlation-id"] = get_correlation_id()
        headers["x-forwarded-for"] = src
        telemetry.inject_headers(headers)
        target = url_for(ROUTES[api]) + _target_path(api, rest)
        try:
            r = await client.request(request.method, target, params=request.query_params, content=await request.body(),
                                     headers=headers)
        except httpx.TimeoutException:
            sp.set_attribute("status", 504)
            telemetry.mark_error(sp, "DEP_TIMEOUT")
            log("gateway.upstream_timeout", "ERROR", error_code="DEP_TIMEOUT", target=ROUTES[api])
            _upstream_failed(api, request.method, 504)
            return JSONResponse(error_body("DEP_TIMEOUT", f"{api} did not respond in time"), status_code=504)
        except httpx.TransportError:
            sp.set_attribute("status", 503)
            telemetry.mark_error(sp, "DEP_UNAVAILABLE")
            log("gateway.upstream_unavailable", "ERROR", error_code="DEP_UNAVAILABLE", target=ROUTES[api])
            _upstream_failed(api, request.method, 503)
            return JSONResponse(error_body("DEP_UNAVAILABLE", f"{api} is unavailable"), status_code=503)
        sp.set_attribute("status", r.status_code)
        if r.status_code >= 500:
            telemetry.mark_error(sp, "UPSTREAM_5XX")
        out_headers = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "content-disposition", "retry-after")}
        out_headers["x-correlation-id"] = headers["x-correlation-id"]
        return Response(r.content, status_code=r.status_code, headers=out_headers)


def _upstream_failed(api: str, method: str, status: int):
    """The backend never answered, so it recorded nothing: count the failed request against it here (in Azure,
    APIM request logs and App Insights dependency failures give the same signal). Feeds *High failure rate*."""
    telemetry.counter("sh.http.requests", service=ROUTES[api], route=f"{method} /api/{api}", status=str(status), success="false")


# legacy convenience aliases (the smoke test and the availability test use /api/... and /synthetic/search-slots)
@app.post("/v1/auth/login", include_in_schema=False)
async def login_alias(request: Request):
    return await proxy("identity", "auth/login", request)


@app.get("/v1/appointments/slots", include_in_schema=False)
async def slots_alias(request: Request):
    return await proxy("appointment", "slots", request)


SYNTHETIC_DEPS = ("appointment-service", "doctor-staff-service")  # the slot-search path: appointment -> doctor-staff


@app.get("/synthetic/search-slots", tags=["probes"])
async def synthetic_search_slots(request: Request):
    """Anonymous target of the Azure availability test `sh-webtest-search-slots` (web tests cannot mint a JWT,
    and every /api route except login and departments needs one). It does not search slots and returns no
    data: it checks /ready (database + event bus) of the services on the slot-search path through the same
    upstream client as /api calls, so a broken gateway -> appointment -> doctor-staff path still fails the
    test. Blocklist and per-source rate limit apply. APIM publishes it as <apim>/app/synthetic/search-slots."""
    src = _source(request)
    if BLOCKED.get(src, 0) > time.time():
        return JSONResponse(error_body("SOURCE_BLOCKED", "This client address is blocked"), status_code=403)
    if not _rate_ok(f"synthetic:{src}"):
        return JSONResponse(error_body("RATE_LIMITED", "Too many requests"), status_code=429, headers={"retry-after": "5"})
    with telemetry.span("gateway.synthetic", route="/synthetic/search-slots") as sp:
        headers = {"x-correlation-id": get_correlation_id(), "x-synthetic": "1"}
        telemetry.inject_headers(headers)
        checks = {}
        for dep in SYNTHETIC_DEPS:
            try:
                r = await client.get(url_for(dep) + "/ready", headers=headers, timeout=10.0)
                checks[dep] = "ready" if r.status_code == 200 else f"not_ready ({r.status_code})"
            except httpx.HTTPError:
                checks[dep] = "unreachable"
        ok = all(v == "ready" for v in checks.values())
        sp.set_attribute("status", 200 if ok else 503)
        if not ok:
            telemetry.mark_error(sp, "DEP_UNAVAILABLE")
            log("gateway.synthetic_failed", "ERROR", error_code="DEP_UNAVAILABLE", checks=checks)
            return JSONResponse(error_body("DEP_UNAVAILABLE", "slot search path not ready", dependencies=checks),
                                status_code=503)
        return {"status": "ok", "checks": checks}


if FRONTEND.exists():
    app.mount("/static", StaticFiles(directory=FRONTEND), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(FRONTEND / "index.html", headers={"cache-control": "no-cache"})
