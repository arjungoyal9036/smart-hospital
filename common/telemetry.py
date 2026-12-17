"""Telemetry set-up (spec 7, Phase 11).

* Traces: OpenTelemetry SDK. W3C trace context is propagated on every HTTP / MCP / A2A call and stored
  in event envelopes. Spans are exported to Azure Monitor when APPLICATIONINSIGHTS_CONNECTION_STRING is
  set, and to the local collector (platform/telemetry) when TELEMETRY_URL is reachable.
* Metrics: the `metric()` facade records to the OTel meter (=> App Insights customMetrics) and to the
  local collector. Dimension values must be low-cardinality; patient ids are rejected.
* Logs: see common/logging.py (structured JSON, shipped by the same background shipper).
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import threading
import time
from typing import Any

import httpx
from opentelemetry import metrics as otel_metrics
from opentelemetry import trace
from opentelemetry.propagate import extract, inject
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Status, StatusCode

from .config import env, url_for

SERVICE_NAME = os.getenv("SERVICE_NAME", "unknown")
_initialised = False
tracer = trace.get_tracer("smarthospital")
meter = otel_metrics.get_meter("smarthospital")


# ---------------------------------------------------------------- shipper to the local collector
class _Shipper:
    """Batches spans, metric points, logs and audit records and posts them to the local collector.
    Failure to ship never affects the business request (telemetry is best effort)."""

    def __init__(self) -> None:
        self.q: queue.Queue = queue.Queue(maxsize=50_000)
        self.url = None
        self._t = None

    def start(self, url: str | None) -> None:
        self.url = url
        if url and not self._t:
            self._t = threading.Thread(target=self._run, daemon=True, name="telemetry-shipper")
            self._t.start()

    def put(self, kind: str, item: dict) -> None:
        if not self.url:
            return
        try:
            self.q.put_nowait((kind, item))
        except queue.Full:
            pass

    def _run(self) -> None:
        client = httpx.Client(timeout=2.0)
        while True:
            batch: dict[str, list] = {}
            try:
                kind, item = self.q.get(timeout=1.0)
                batch.setdefault(kind, []).append(item)
                while len(batch.get(kind, [])) < 500:
                    kind, item = self.q.get_nowait()
                    batch.setdefault(kind, []).append(item)
            except queue.Empty:
                pass
            if batch:
                try:
                    client.post(f"{self.url}/v1/ingest", json={"service": SERVICE_NAME, **batch})
                except Exception:
                    pass

    def flush(self, timeout: float = 2.0) -> None:
        end = time.time() + timeout
        while not self.q.empty() and time.time() < end:
            time.sleep(0.05)


shipper = _Shipper()


class CollectorSpanExporter(SpanExporter):
    def export(self, spans) -> SpanExportResult:
        for s in spans:
            ctx = s.get_span_context()
            parent = s.parent.span_id if s.parent else None
            if s.name.startswith("fastapi.") or (s.name == "db.query" and parent is None):
                continue  # background polling queries / framework internals: noise
            attrs = safe_attributes(dict(s.attributes or {}))
            shipper.put("spans", {
                "trace_id": format(ctx.trace_id, "032x"),
                "span_id": format(ctx.span_id, "016x"),
                "parent_id": format(parent, "016x") if parent else None,
                "name": s.name,
                "service": s.resource.attributes.get("service.name", SERVICE_NAME),
                "kind": str(s.kind).split(".")[-1],
                "start": s.start_time / 1e9,
                "duration_ms": round((s.end_time - s.start_time) / 1e6, 2),
                "status": "error" if s.status.status_code == StatusCode.ERROR else "ok",
                "attributes": attrs,
            })
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        pass


def setup_telemetry(service_name: str) -> None:
    """Call once at start-up. The service name becomes the cloud role name."""
    global _initialised, SERVICE_NAME, tracer, meter
    if _initialised:
        return
    _initialised = True
    SERVICE_NAME = service_name
    os.environ["SERVICE_NAME"] = service_name
    os.environ.setdefault("OTEL_SERVICE_NAME", service_name)

    conn = env("APPLICATIONINSIGHTS_CONNECTION_STRING")
    if conn:
        try:  # Azure Monitor distro: traces, metrics and logs to Application Insights
            from azure.monitor.opentelemetry import configure_azure_monitor
            configure_azure_monitor(connection_string=conn)
        except Exception as exc:  # pragma: no cover - only in Azure images
            print(json.dumps({"level": "WARNING", "event": "telemetry.azure_monitor_unavailable", "error": str(exc)}))
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        trace.set_tracer_provider(provider)
    collector = env("TELEMETRY_URL", url_for("telemetry")) if env("TELEMETRY_DISABLED") != "1" else None
    if collector:
        shipper.start(collector)
        provider.add_span_processor(BatchSpanProcessor(CollectorSpanExporter(), schedule_delay_millis=500))
    tracer = trace.get_tracer("smarthospital")
    meter = otel_metrics.get_meter("smarthospital")
    atexit.register(shipper.flush)


# ---------------------------------------------------------------- metrics facade (spec 7.3)
_instruments: dict[str, Any] = {}
_BANNED_DIMENSIONS = {"patient_id", "patient_ref", "name", "user_id", "phone", "email"}


def metric(name: str, value: float = 1, kind: str = "counter", /, **dims: Any) -> None:
    for k in dims:
        if k in _BANNED_DIMENSIONS:
            raise ValueError(f"metric dimension {k} is not allowed (high cardinality / personal data)")
    dims = {k: str(v) for k, v in dims.items() if v is not None}
    try:
        inst = _instruments.get(name)
        if inst is None:
            if kind == "counter":
                inst = meter.create_counter(name)
            elif kind == "histogram":
                inst = meter.create_histogram(name)
            else:
                inst = meter.create_gauge(name) if hasattr(meter, "create_gauge") else meter.create_histogram(name)
            _instruments[name] = inst
        if kind == "counter":
            inst.add(value, dims)
        elif kind == "histogram":
            inst.record(value, dims)
        else:
            inst.set(value, dims) if hasattr(inst, "set") else inst.record(value, dims)
    except Exception:
        pass
    shipper.put("metrics", {"name": name, "kind": kind, "value": float(value), "dims": dims, "ts": time.time()})


def counter(name: str, value: float = 1, /, **dims: Any) -> None:
    metric(name, value, "counter", **dims)


def histogram(name: str, value: float, /, **dims: Any) -> None:
    metric(name, value, "histogram", **dims)


def gauge(name: str, value: float, /, **dims: Any) -> None:
    metric(name, value, "gauge", **dims)


# ---------------------------------------------------------------- tracing helpers
def current_ids() -> tuple[str | None, str | None]:
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid:
        return None, None
    return format(ctx.trace_id, "032x"), format(ctx.span_id, "016x")


def current_traceparent() -> str | None:
    carrier: dict[str, str] = {}
    inject(carrier)
    return carrier.get("traceparent")


def inject_headers(headers: dict) -> dict:
    inject(headers)
    return headers


def context_from_traceparent(traceparent: str | None):
    return extract({"traceparent": traceparent}) if traceparent else None


def safe_attributes(attrs: dict) -> dict:
    """Span attributes never carry personal data: forbidden keys are dropped and query strings removed
    from URLs (search terms could identify a patient)."""
    from .privacy import forbidden_key, mask_text
    out = {}
    for k, v in attrs.items():
        if v is None or forbidden_key(k.replace(".", "_")):
            continue
        if isinstance(v, str):
            if k in ("http.url", "http.target", "url.full", "url.query"):
                v = v.split("?", 1)[0]
            v = mask_text(v)
        out[k] = v
    return out


def span(name: str, **attrs: Any):
    """Context manager for a custom span with safe attributes."""
    return tracer.start_as_current_span(name, attributes=safe_attributes(attrs))


def mark_error(sp, code: str, message: str = "") -> None:
    try:
        sp.set_attribute("error.code", code)
        sp.set_status(Status(StatusCode.ERROR, code))
    except Exception:
        pass


def emit_audit(record: dict) -> None:
    """Audit events go to a separate, access-controlled sink (spec 7.12)."""
    shipper.put("audit", record)


def emit_log(record: dict) -> None:
    shipper.put("logs", record)
