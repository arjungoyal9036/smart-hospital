"""Identity and Access Service: sign-in, token issue (short-lived signed JWT with role claim), roles,
audit of sign-ins and failed logins (IAM-1, Phase 4)."""
from __future__ import annotations

import time

import bcrypt
from fastapi import Depends, Request
from pydantic import BaseModel, Field

from common import telemetry
from common.audit import audit
from common.auth import ROLES, Caller, issue_token, require_role
from common.config import TOKEN_TTL_MIN
from common.db import Column, Database, DateTime, Integer, String, declarative_base, platform_tables, utcnow
from common.errors import AppError
from common.logging import log
from common.seed import load_seed
from common.service import create_service

SERVICE = "identity-service"
Base = declarative_base()
Outbox, ProcessedEvent, Audit, FailedWork = platform_tables(Base)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(64), unique=True, nullable=False)
    password_hash = Column(String(100), nullable=False)
    role = Column(String(32), nullable=False)
    patient_id = Column(String(16))
    doctor_id = Column(String(16))
    display = Column(String(80))
    failed_attempts = Column(Integer, default=0)
    locked_until = Column(DateTime)


db = Database(SERVICE)
Base.metadata.create_all(db.engine)
PASSWORD = "CityCare@2026"


def _seed():
    with db.session() as s:
        if s.query(User).count():
            return
        h = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=8)).decode()
        for u in load_seed("users"):
            s.add(User(username=u["username"], password_hash=h, role=u["role"], patient_id=u.get("patient_id"),
                       doctor_id=u.get("doctor_id"), display=u.get("display")))


_seed()
app = create_service(SERVICE, title="Identity and Access Service", db=db, Outbox=Outbox,
                     description="Sign-in, token issue, roles and access audit.")


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class RegisterPatientUser(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    patient_id: str
    display: str | None = None


@app.post("/v1/auth/login", tags=["v1"])
def login(body: LoginRequest, request: Request):
    src = request.headers.get("x-forwarded-for") or (request.client.host if request.client else None)
    with db.session() as s:
        u = s.query(User).filter(User.username == body.username).one_or_none()
        ok = u is not None and bcrypt.checkpw(body.password.encode(), u.password_hash.encode())
        if not ok:
            telemetry.counter("sh.auth.failures", reason="bad_credentials", service=SERVICE)
            telemetry.counter("sh.auth.logins", outcome="failed")
            log("auth.login_failed", "WARNING", audit=True, reason="bad_credentials", source=src)
            telemetry.emit_audit({"action": "access.denied", "reason": "bad_credentials", "service": SERVICE,
                                  "resource": "auth/login", "source": src, "ts": time.time(), "user_role": None})
            raise AppError("AUTH_INVALID", "Invalid username or password", 401)
        tok = issue_token(f"u{u.id}", u.role, patient_id=u.patient_id, display=u.display,
                          extra={"did": u.doctor_id} if u.doctor_id else None)
        c = Caller(user_id=f"u{u.id}", role=u.role, patient_id=u.patient_id)
        audit(s, Audit, c, "auth.login", "auth/login", patient_id=u.patient_id, source=src, purpose="sign-in")
        telemetry.counter("sh.auth.logins", outcome="ok", role=u.role)
        return {"access_token": tok, "token_type": "bearer", "expires_in": TOKEN_TTL_MIN * 60,
                "user": {"id": f"u{u.id}", "role": u.role, "patient_id": u.patient_id, "doctor_id": u.doctor_id,
                         "display": u.display}}


@app.get("/v1/auth/me", tags=["v1"])
def me(c: Caller = Depends(require_role(*ROLES))):
    return {"id": c.user_id, "role": c.role, "patient_id": c.patient_id, "doctor_id": c.claims.get("did"),
            "display": c.display, "expires_at": c.claims.get("exp")}


@app.get("/v1/roles", tags=["v1"])
def roles(c: Caller = Depends(require_role(*ROLES))):
    from common.auth import ROLES as R
    return {"roles": R, "matrix": "see docs/design-note.md section 'Role-based access' (spec 6.2)"}


@app.post("/v1/users/patient", status_code=201, tags=["v1"])
def create_patient_user(body: RegisterPatientUser, c: Caller = Depends(require_role("receptionist", "administrator"))):
    with db.session() as s:
        if s.query(User).filter(User.username == body.username).count():
            raise AppError("DB_CONFLICT", "username taken", 409)
        u = User(username=body.username, role="patient", patient_id=body.patient_id, display=body.display,
                 password_hash=bcrypt.hashpw(body.password.encode(), bcrypt.gensalt(rounds=8)).decode())
        s.add(u)
        audit(s, Audit, c, "write.user", "users", patient_id=body.patient_id)
    return {"username": body.username, "role": "patient"}


@app.get("/v1/auth/audit", tags=["v1"])
def sign_in_audit(limit: int = 50, c: Caller = Depends(require_role("administrator", "sre"))):
    with db.session() as s:
        rows = s.query(Audit).order_by(Audit.id.desc()).limit(min(limit, 200)).all()
        return [{"ts": r.ts.isoformat() + "Z", "role": r.role, "action": r.action, "source": r.source,
                 "outcome": r.outcome} for r in rows]


_ = utcnow
