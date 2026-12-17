"""Structured JSON logging (spec 7.4). Use `log(event, **fields)`; personal data keys are dropped."""
from __future__ import annotations

import json
import logging as _pylogging
import sys
import time
from datetime import datetime, timezone

from . import telemetry
from .config import LOG_LEVEL
from .context import caller_var, correlation_id_var
from .privacy import scrub

_LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
_min_level = _LEVELS.get((LOG_LEVEL or "INFO").upper(), 20)
_service = "unknown"


def setup_logging(service_name: str) -> None:
    global _service
    _service = service_name
    # quieten library loggers; our own records are JSON lines on stdout
    for noisy in ("httpx", "uvicorn.access", "httpcore"):
        _pylogging.getLogger(noisy).setLevel(_pylogging.WARNING)


def log(event: str, level: str = "INFO", **fields) -> dict:
    level = level.upper()
    trace_id, span_id = telemetry.current_ids()
    caller = caller_var.get()
    rec = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "level": level,
        "service": _service,
        "event": event,
        "trace_id": trace_id,
        "span_id": span_id,
        "correlation_id": correlation_id_var.get(),
    }
    if caller is not None and "user_role" not in fields:
        rec["user_role"] = getattr(caller, "role", None)
    rec.update(scrub(fields))
    rec = {k: v for k, v in rec.items() if v is not None}
    if _LEVELS.get(level, 20) >= _min_level:
        try:
            sys.stdout.write(json.dumps(rec, default=str) + "\n")
            sys.stdout.flush()
        except Exception:
            pass
    if _AZ_BRIDGE:
        # Azure: Python logging -> azure-monitor-opentelemetry -> AppTraces (Message == event, fields in Properties)
        _bridge.log(_LEVELS.get(level, 20), event, extra={k: (str(v) if isinstance(v, bool) else v)
                                                          for k, v in rec.items() if k not in ("ts", "level")})
    rec["_t"] = time.time()
    telemetry.emit_log(rec)
    return rec


_AZ_BRIDGE = bool(__import__("os").getenv("APPLICATIONINSIGHTS_CONNECTION_STRING"))
_bridge = _pylogging.getLogger("smarthospital")
_bridge.setLevel(_pylogging.DEBUG)
_bridge.propagate = True
