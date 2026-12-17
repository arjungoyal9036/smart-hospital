"""JWT validation and role/patient-scope checks (spec 6.2, 6.3, IAM-1). Deny by default; every 401/403
is logged as access.denied (audit=true) and counted in sh.auth.failures."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

import jwt
from fastapi import Request

from . import telemetry
from .config import JWT_AUDIENCE, JWT_ISSUER, JWT_SECRET, TOKEN_TTL_MIN
from .context import caller_var
from .errors import AppError
from .logging import log
from .privacy import patient_ref

ROLES = ["patient", "receptionist", "doctor", "nurse", "lab_technician", "pharmacist",
         "billing_officer", "administrator", "sre"]
STAFF = [r for r in ROLES if r not in ("patient", "sre")]


@dataclass
class Caller:
    user_id: str
    role: str
    patient_id: str | None = None
    display: str | None = None
    token: str | None = None
    agent: str | None = None
    claims: dict = field(default_factory=dict)

    @property
    def is_service(self) -> bool:
        return self.role == "service"


def issue_token(user_id: str, role: str, patient_id: str | None = None, display: str | None = None,
                ttl_min: int | None = None, extra: dict | None = None) -> str:
    now = int(time.time())
    claims = {
        "iss": JWT_ISSUER, "aud": JWT_AUDIENCE, "sub": user_id, "role": role, "iat": now,
        "exp": now + 60 * (ttl_min or TOKEN_TTL_MIN), "jti": uuid.uuid4().hex,
    }
    if patient_id:
        claims["pid"] = patient_id
    if display:
        claims["dsp"] = display  # display label for the UI (staff only; never logged)
    if extra:
        claims.update(extra)
    return jwt.encode(claims, JWT_SECRET, algorithm="HS256")


_service_tokens: dict[str, tuple[str, float]] = {}


def service_token(service_name: str) -> str:
    """Short-lived token a service uses for its own calls (event consumers, relays). In Azure this is
    replaced by a managed-identity token; the role claim is 'service'."""
    tok, exp = _service_tokens.get(service_name, (None, 0))
    if not tok or exp - time.time() < 60:
        tok = issue_token(f"svc:{service_name}", "service", ttl_min=15)
        _service_tokens[service_name] = (tok, time.time() + 15 * 60)
    return tok


def decode(token: str) -> dict:
    return jwt.decode(token, JWT_SECRET, algorithms=["HS256"], audience=JWT_AUDIENCE, issuer=JWT_ISSUER)


def _deny(request: Request, status: int, code: str, reason: str, role: str | None = None):
    telemetry.counter("sh.auth.failures", reason=reason, service=telemetry.SERVICE_NAME)
    log("access.denied", "WARNING", audit=True, error_code=code, reason=reason, user_role=role,
        operation=f"{request.method} {request.url.path}", status=status,
        source=request.headers.get("x-forwarded-for") or (request.client.host if request.client else None))
    telemetry.emit_audit({"action": "access.denied", "reason": reason, "user_role": role, "status": status,
                          "service": telemetry.SERVICE_NAME, "resource": request.url.path,
                          "source": request.headers.get("x-forwarded-for") or (request.client.host if request.client else None),
                          "ts": time.time()})
    raise AppError(code, "Not authenticated" if status == 401 else "Forbidden", status)


def caller_from_request(request: Request) -> Caller:
    authz = request.headers.get("authorization", "")
    if not authz.lower().startswith("bearer "):
        _deny(request, 401, "AUTH_INVALID", "missing_token")
    token = authz.split(" ", 1)[1].strip()
    try:
        claims = decode(token)
    except jwt.ExpiredSignatureError:
        _deny(request, 401, "AUTH_INVALID", "expired_token")
    except jwt.InvalidTokenError:
        log("auth.token_invalid", "WARNING", audit=True, error_code="AUTH_INVALID")
        _deny(request, 401, "AUTH_INVALID", "invalid_token")
    c = Caller(user_id=claims["sub"], role=claims.get("role", ""), patient_id=claims.get("pid"),
               display=claims.get("dsp"), token=token, agent=request.headers.get("x-agent-name"), claims=claims)
    caller_var.set(c)
    return c


def require_role(*roles: str):
    """FastAPI dependency. 'service' (internal service identity) is accepted only when listed."""
    def dep(request: Request) -> Caller:
        c = caller_from_request(request)
        if roles and c.role not in roles:
            _deny(request, 403, "AUTH_FORBIDDEN", "role_not_permitted", c.role)
        return c
    return dep


def require_any():
    return require_role()


def ensure_patient_scope(request: Request, caller: Caller, patient_id: str) -> None:
    """Patients may only touch their own records (spec 6.2 'O')."""
    if caller.role == "patient" and caller.patient_id != patient_id:
        log("access.denied", "WARNING", audit=True, reason="patient_scope", patient_ref=patient_ref(patient_id))
        _deny(request, 403, "AUTH_FORBIDDEN", "patient_scope", caller.role)
