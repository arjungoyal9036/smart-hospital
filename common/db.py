"""Database per service (spec 3.2). Each service has its own engine + metadata; there are no cross-service
joins. SQLite locally (one file per service), PostgreSQL Flexible Server in Azure via DATABASE_URL.
Every statement produces a db.query span (statement type and duration only, never values)."""
from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, Column, DateTime, Float, Integer, String, Text, create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker

from . import telemetry
from .config import database_url

CHAOS = {"db_delay_ms": 0}  # drill 2: make this service's database slow


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Database:
    def __init__(self, service: str):
        url = database_url(service)
        kw = {"pool_pre_ping": True}
        if url.startswith("sqlite"):
            kw["connect_args"] = {"check_same_thread": False, "timeout": 30}
        else:
            kw.update(pool_size=10, max_overflow=20)
        self.engine = create_engine(url, **kw)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.service = service
        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _pragma(dbapi_conn, _):
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA busy_timeout=30000")
                cur.execute("PRAGMA synchronous=NORMAL")
                cur.close()

        @event.listens_for(self.engine, "before_cursor_execute")
        def _before(conn, cursor, statement, params, context, executemany):
            conn.info.setdefault("t0", []).append(time.perf_counter())
            if CHAOS["db_delay_ms"]:
                time.sleep(CHAOS["db_delay_ms"] / 1000)

        @event.listens_for(self.engine, "after_cursor_execute")
        def _after(conn, cursor, statement, params, context, executemany):
            t0 = conn.info["t0"].pop()
            dur = (time.perf_counter() - t0) * 1000
            stype = statement.lstrip().split(" ", 1)[0].upper()
            telemetry.histogram("sh.db.query_ms", dur, service=service, statement=stype)
            if stype in ("PRAGMA",):
                return
            now_ns = time.time_ns()
            sp = telemetry.tracer.start_span("db.query", start_time=now_ns - int(dur * 1e6),
                                             attributes={"db.system": self.engine.dialect.name,
                                                         "db.statement_type": stype, "duration_ms": round(dur, 2)})
            sp.end(end_time=now_ns)

    @contextmanager
    def session(self):
        s = self.Session()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def ping(self) -> None:
        with self.engine.connect() as c:
            c.exec_driver_sql("SELECT 1")


def platform_tables(Base):
    """Tables every service owns in its own database: outbox, processed events (idempotency),
    audit (append-only) and failed_work (items that need follow-up / re-drive)."""

    class Outbox(Base):
        __tablename__ = "outbox"
        event_id = Column(String(64), primary_key=True)
        topic = Column(String(64), nullable=False)
        event_type = Column(String(64), nullable=False)
        payload = Column(JSON, nullable=False)
        status = Column(String(16), default="pending", index=True)
        attempts = Column(Integer, default=0)
        created_at = Column(DateTime, default=utcnow)
        sent_at = Column(DateTime)

    class ProcessedEvent(Base):
        __tablename__ = "processed_events"
        event_id = Column(String(64), primary_key=True)
        event_type = Column(String(64))
        processed_at = Column(DateTime, default=utcnow)

    class Audit(Base):
        __tablename__ = "audit_log"
        id = Column(Integer, primary_key=True, autoincrement=True)
        ts = Column(DateTime, default=utcnow, index=True)
        actor = Column(String(64))
        role = Column(String(32))
        action = Column(String(64))
        resource = Column(String(128))
        patient_ref = Column(String(32), index=True)
        purpose = Column(String(128))
        source = Column(String(64))
        correlation_id = Column(String(64))
        agent = Column(String(64))
        outcome = Column(String(16), default="ok")

    class FailedWork(Base):
        __tablename__ = "failed_work"
        id = Column(Integer, primary_key=True, autoincrement=True)
        kind = Column(String(32))
        ref = Column(String(128))
        error_code = Column(String(32))
        payload = Column(JSON)
        created_at = Column(DateTime, default=utcnow)
        redriven = Column(Boolean, default=False)

    return Outbox, ProcessedEvent, Audit, FailedWork


__all__ = ["Database", "platform_tables", "utcnow", "Column", "String", "Integer", "Float", "Boolean",
           "DateTime", "JSON", "Text", "declarative_base"]
