"""Error taxonomy (spec 7.9) and the consistent error format: {error: {code, message, correlation_id}}."""
from __future__ import annotations

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import trace

from . import telemetry
from .context import get_correlation_id
from .logging import log

RETRYABLE = {"DEP_TIMEOUT", "DEP_UNAVAILABLE", "DB_ERROR", "EVENT_PUBLISH_FAILED", "LLM_RATE_LIMIT", "LLM_TIMEOUT"}


class AppError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, **extra):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra


def NotFound(what: str) -> AppError:
    return AppError("NOT_FOUND", f"{what} not found", 404)


def Conflict(message: str) -> AppError:
    return AppError("DB_CONFLICT", message, 409)


def Validation(message: str) -> AppError:
    return AppError("VALIDATION_ERROR", message, 422)


def error_body(code: str, message: str, **extra) -> dict:
    return {"error": {"code": code, "message": message, "correlation_id": get_correlation_id(), **extra}}


def install_error_handlers(app) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        sp = trace.get_current_span()
        telemetry.mark_error(sp, exc.code)
        level = "ERROR" if exc.status >= 500 else "WARNING"
        log("request.error", level, error_code=exc.code, operation=f"{request.method} {request.url.path}",
            status=exc.status)
        return JSONResponse(error_body(exc.code, exc.message, **exc.extra), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        # never echo input values back into logs: only field locations
        fields = [".".join(str(p) for p in e.get("loc", [])) for e in exc.errors()]
        log("request.invalid", "WARNING", error_code="VALIDATION_ERROR",
            operation=f"{request.method} {request.url.path}", status=422, fields=fields)
        return JSONResponse(error_body("VALIDATION_ERROR", "Invalid input", fields=fields), status_code=422)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        sp = trace.get_current_span()
        try:
            sp.record_exception(exc)
        except Exception:
            pass
        telemetry.mark_error(sp, "INTERNAL_ERROR")
        log("request.exception", "ERROR", error_code="INTERNAL_ERROR", exception=type(exc).__name__,
            operation=f"{request.method} {request.url.path}", status=500)
        return JSONResponse(error_body("INTERNAL_ERROR", "Unexpected error"), status_code=500)
