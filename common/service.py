"""Service template (Phase 3): every service is created through `create_service` so it gets the same
standards - /health and /ready probes, versioned /v1 routes, correlation-id middleware, server spans,
RED metrics, error format, outbox relay, consumers, admin endpoints (failed work re-drive, chaos for drills)."""
from __future__ import annotations

import time
from typing import Callable

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.propagate import extract
from starlette.middleware.base import BaseHTTPMiddleware

from . import telemetry
from .auth import Caller, require_role
from .config import url_for
from .context import correlation_id_var, new_correlation_id
from .db import CHAOS
from .errors import error_body, install_error_handlers
from .events import Consumer, OutboxRelay, TOPOLOGY, bus
from .logging import log, setup_logging


class TelemetryMiddleware(BaseHTTPMiddleware):
    """Reads/creates x-correlation-id, continues the caller's trace, records RED metrics."""

    async def dispatch(self, request: Request, call_next):
        cid = request.headers.get("x-correlation-id") or new_correlation_id()
        token = correlation_id_var.set(cid)
        path = request.url.path
        quiet = path in ("/health", "/ready", "/metrics") or path.startswith("/admin/stats")
        route = path
        t0 = time.perf_counter()
        ctx = extract(dict(request.headers))
        status = 500
        if quiet:  # liveness/readiness probes are not traced (noise); they are measured by the supervisor
            try:
                return await call_next(request)
            finally:
                correlation_id_var.reset(token)
        with telemetry.tracer.start_as_current_span(
                f"{request.method} {path}", context=ctx, kind=trace.SpanKind.SERVER,
                attributes={"http.method": request.method, "http.route": path}) as sp:
            try:
                response = await call_next(request)
                status = response.status_code
            except Exception:
                status = 500
                raise
            finally:
                dur = (time.perf_counter() - t0) * 1000
                r = request.scope.get("route")
                route = getattr(r, "path", path)
                sp.update_name(f"{request.method} {route}")
                sp.set_attribute("http.route", route)
                sp.set_attribute("http.status_code", status)
                if status >= 500:
                    sp.set_status(trace.Status(trace.StatusCode.ERROR))
                if not quiet:
                    telemetry.counter("sh.http.requests", service=telemetry.SERVICE_NAME, route=f"{request.method} {route}",
                                      status=str(status), success=str(status < 500).lower())
                    telemetry.histogram("sh.http.duration_ms", dur, service=telemetry.SERVICE_NAME,
                                        route=f"{request.method} {route}")
                    log("http.request", "INFO" if status < 500 else "ERROR", operation=f"{request.method} {route}",
                        duration_ms=round(dur, 1), status=status)
                correlation_id_var.reset(token)
        response.headers["x-correlation-id"] = cid
        return response


def create_service(name: str, *, title: str, db=None, Outbox=None, ProcessedEvent=None, FailedWork=None,
                   consumers: dict[str, dict] | None = None, ready_checks: list[Callable] | None = None,
                   background: list[Callable] | None = None, description: str = "") -> FastAPI:
    """consumers: {topic: {event_type: handler}} - subscription name is the service name."""
    setup_logging(name)
    telemetry.setup_telemetry(name)
    kw = dict(title=title, version="1.0.0", description=description,
              openapi_tags=[{"name": "v1", "description": "Versioned business API"}])
    try:  # newer FastAPI has native OTel spans; ours (TelemetryMiddleware) are the single source
        app = FastAPI(**kw, telemetry={"tracing": False, "metrics": False, "logs": False})
    except TypeError:
        app = FastAPI(**kw)
    app.add_middleware(TelemetryMiddleware)
    install_error_handlers(app)
    app.state.consumers = []

    @app.get("/health", tags=["probes"])
    def health():
        return {"status": "ok", "service": name}

    @app.get("/ready", tags=["probes"])
    def ready():
        problems = []
        if db is not None:
            try:
                db.ping()
            except Exception:
                problems.append("database")
        if Outbox is not None or consumers:
            try:
                import httpx
                if hasattr(bus(), "url"):
                    httpx.get(url_for("broker") + "/health", timeout=1.0).raise_for_status()
            except Exception:
                problems.append("service_bus")
        for chk in ready_checks or []:
            try:
                chk()
            except Exception:
                problems.append(chk.__name__)
        if problems:
            return JSONResponse(error_body("DEP_UNAVAILABLE", "not ready", dependencies=problems), status_code=503)
        return {"status": "ready"}

    @app.post("/admin/chaos", tags=["admin"])
    def chaos(body: dict, caller: Caller = Depends(require_role("sre", "administrator"))):
        """Incident drill hook: {db_delay_ms: 600} slows every query of this service."""
        CHAOS["db_delay_ms"] = int(body.get("db_delay_ms", 0))
        log("chaos.set", "WARNING", db_delay_ms=CHAOS["db_delay_ms"])
        return {"chaos": CHAOS}

    if FailedWork is not None and db is not None:
        @app.get("/admin/failed-work", tags=["admin"])
        def failed_work(caller: Caller = Depends(require_role("sre", "administrator"))):
            with db.session() as s:
                rows = s.query(FailedWork).order_by(FailedWork.id.desc()).limit(100).all()
                return [{"id": r.id, "kind": r.kind, "ref": r.ref, "error_code": r.error_code,
                         "created_at": r.created_at.isoformat() + "Z", "redriven": r.redriven} for r in rows]

    @app.on_event("startup")
    def _start():
        if db is not None:
            pass
        if Outbox is not None and db is not None:
            OutboxRelay(db, Outbox).start()
        for topic, handlers in (consumers or {}).items():
            sub = name
            if sub not in TOPOLOGY["topics"].get(topic, {}).get("subscriptions", {}):
                raise RuntimeError(f"CONFIG_ERROR: no subscription {sub} on {topic}")
            c = Consumer(db, ProcessedEvent, topic, sub, handlers, FailedWork)
            c.start()
            app.state.consumers.append(c)
        for fn in background or []:
            import threading
            threading.Thread(target=fn, daemon=True, name=fn.__name__).start()
        log("service.started", version="1.0.0")

    return app
