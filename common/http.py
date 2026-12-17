"""Resilient service-to-service HTTP client (spec 2.3 Resilience, 4.4): timeout on every call, retry with
exponential backoff for idempotent calls, a circuit breaker per target, and propagation of
traceparent + x-correlation-id + the caller's token (identity propagation for defence in depth)."""
from __future__ import annotations

import threading
import time

import httpx

from . import telemetry
from .auth import service_token
from .config import url_for
from .context import caller_var, get_correlation_id
from .errors import AppError
from .logging import log


class CircuitBreaker:
    def __init__(self, target: str, threshold: int = 5, reset_after: float = 20.0):
        self.target, self.threshold, self.reset_after = target, threshold, reset_after
        self.failures, self.opened_at, self.lock = 0, 0.0, threading.Lock()

    @property
    def state(self) -> str:
        if self.failures < self.threshold:
            return "closed"
        return "half_open" if time.time() - self.opened_at > self.reset_after else "open"

    def allow(self) -> bool:
        return self.state != "open"

    def success(self) -> None:
        with self.lock:
            if self.failures >= self.threshold:
                log("circuit.closed", target=self.target)
                telemetry.counter("sh.circuit.events", target=self.target, state="closed")
            self.failures = 0

    def failure(self) -> None:
        with self.lock:
            self.failures += 1
            if self.failures == self.threshold or (self.failures > self.threshold and self.state == "half_open"):
                self.opened_at = time.time()
                log("circuit.opened", "WARNING", target=self.target, dependency=self.target)
                telemetry.counter("sh.circuit.events", target=self.target, state="open")


_breakers: dict[str, CircuitBreaker] = {}
_client = httpx.Client(timeout=httpx.Timeout(4.0, connect=1.5), limits=httpx.Limits(max_connections=200))


class ServiceClient:
    def __init__(self, component: str, timeout: float = 4.0, retries: int = 2):
        self.component = component
        self.timeout, self.retries = timeout, retries
        self.breaker = _breakers.setdefault(component, CircuitBreaker(component))

    @property
    def base(self) -> str:
        return url_for(self.component)

    def _headers(self, token: str | None, extra: dict | None) -> dict:
        h = {"x-correlation-id": get_correlation_id()}
        caller = caller_var.get()
        tok = token or (caller.token if caller is not None and getattr(caller, "token", None) else None)
        h["authorization"] = f"Bearer {tok or service_token(telemetry.SERVICE_NAME)}"
        if caller is not None and getattr(caller, "agent", None):
            h["x-agent-name"] = caller.agent
        telemetry.inject_headers(h)
        if extra:
            h.update(extra)
        return h

    def request(self, method: str, path: str, *, json=None, params=None, token: str | None = None,
                headers: dict | None = None, idempotent: bool | None = None, raw: bool = False):
        if not self.breaker.allow():
            telemetry.counter("sh.dependency.failures", target=self.component, code="CIRCUIT_OPEN")
            raise AppError("DEP_UNAVAILABLE", f"{self.component} unavailable (circuit open)", 503)
        idempotent = method.upper() in ("GET", "PUT", "DELETE") if idempotent is None else idempotent
        attempts = 1 + (self.retries if idempotent else 0)
        last: Exception | None = None
        for i in range(attempts):
            t0 = time.perf_counter()
            with telemetry.span("http.client", **{"peer.service": self.component, "http.method": method,
                                                  "url.path": path}) as sp:
                try:
                    r = _client.request(method, self.base + path, json=json, params=params,
                                        headers=self._headers(token, headers), timeout=self.timeout)
                    dur = (time.perf_counter() - t0) * 1000
                    sp.set_attribute("http.status_code", r.status_code)
                    telemetry.histogram("sh.dependency.duration_ms", dur, target=self.component)
                    if r.status_code >= 500:
                        raise httpx.HTTPStatusError("server error", request=r.request, response=r)
                    self.breaker.success()
                    if raw:
                        return r
                    if r.status_code >= 400:
                        try:
                            err = r.json().get("error", {})
                        except Exception:
                            err = {}
                        raise AppError(err.get("code", "DEP_ERROR"), err.get("message", f"{self.component} error"),
                                       r.status_code)
                    return r.json() if r.content else None
                except AppError:
                    raise
                except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
                    last = exc
                    self.breaker.failure()
                    code = "DEP_TIMEOUT" if isinstance(exc, httpx.TimeoutException) else "DEP_UNAVAILABLE"
                    telemetry.mark_error(sp, code)
                    telemetry.counter("sh.dependency.failures", target=self.component, code=code)
                    if i < attempts - 1:
                        time.sleep(0.2 * (2 ** i))
        code = "DEP_TIMEOUT" if isinstance(last, httpx.TimeoutException) else "DEP_UNAVAILABLE"
        log("dependency.failed", "ERROR", error_code=code, target=self.component, operation=f"{method} {path}")
        raise AppError(code, f"{self.component} did not respond", 503 if code == "DEP_UNAVAILABLE" else 504)

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)

    def put(self, path, **kw):
        return self.request("PUT", path, **kw)
