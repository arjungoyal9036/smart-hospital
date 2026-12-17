"""Request-scoped context: correlation id and caller identity travel with every log, span and call."""
from __future__ import annotations

import contextvars
import uuid

correlation_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("correlation_id", default=None)
caller_var: contextvars.ContextVar[object | None] = contextvars.ContextVar("caller", default=None)


def new_correlation_id() -> str:
    return "c-" + uuid.uuid4().hex[:12]


def get_correlation_id() -> str:
    cid = correlation_id_var.get()
    if not cid:
        cid = new_correlation_id()
        correlation_id_var.set(cid)
    return cid


def set_correlation_id(cid: str | None) -> None:
    correlation_id_var.set(cid or new_correlation_id())
