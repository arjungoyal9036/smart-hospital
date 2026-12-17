"""Run the whole platform on one machine (no Docker, no Azure needed).

    python scripts/run_local.py            # start everything, open http://localhost:8000
    python scripts/run_local.py --reset    # wipe .data first (fresh synthetic databases)

Acts as a tiny Container Apps stand-in: one process ("replica") per component, liveness probing on
/health, automatic restart of crashed processes (restart counts feed the 'container instability'
alert), and a control API on :8099 used by the incident drills (stop / start a service)."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common.config import PORTS  # noqa: E402

COMPONENTS = [  # (name, module) - order = start order
    ("broker", "devplatform.broker.main:app"),
    ("telemetry", "devplatform.telemetry.main:app"),
    ("identity-service", "services.identity.app.main:app"),
    ("patient-service", "services.patient.app.main:app"),
    ("doctor-staff-service", "services.doctor_staff.app.main:app"),
    ("appointment-service", "services.appointment.app.main:app"),
    ("emr-service", "services.emr.app.main:app"),
    ("lab-service", "services.lab.app.main:app"),
    ("pharmacy-service", "services.pharmacy.app.main:app"),
    ("billing-service", "services.billing.app.main:app"),
    ("bed-ward-service", "services.bed_ward.app.main:app"),
    ("notification-service", "services.notification.app.main:app"),
    ("mcp-servers", "agents.mcp_servers.main:app"),
    ("concierge-agent", "agents.concierge.main:app"),
    ("triage-agent", "agents.triage.main:app"),
    ("clinical-docs-agent", "agents.clinical_docs.main:app"),
    ("lab-results-agent", "agents.lab_results.main:app"),
    ("pharmacy-safety-agent", "agents.pharmacy_safety.main:app"),
    ("billing-insurance-agent", "agents.billing_insurance.main:app"),
    ("operations-agent", "agents.operations.main:app"),
    ("orchestrator-agent", "agents.orchestrator.main:app"),
    ("gateway", "gateway.main:app"),
]
LOGS = ROOT / ".data" / "logs"


class Proc:
    def __init__(self, name, module):
        self.name, self.module, self.port = name, module, PORTS[name]
        self.p: subprocess.Popen | None = None
        self.restarts = deque()
        self.total_restarts = 0
        self.stopped = False
        self.healthy = False
        self.started_at = None
        self.revision = 1
        self.fails = 0

    def start(self):
        LOGS.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, "SERVICE_NAME": self.name, "PYTHONPATH": str(ROOT), "PYTHONUNBUFFERED": "1",
               "SH_REVISION": f"{self.name}--r{self.revision}"}
        log = open(LOGS / f"{self.name}.log", "ab")
        self.p = subprocess.Popen([sys.executable, "-m", "uvicorn", self.module, "--host", "127.0.0.1", "--port",
                                   str(self.port), "--log-level", "warning", "--no-access-log"],
                                  cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
        self.started_at = time.time()
        self.stopped = False
        self.fails = 0

    def stop(self):
        self.stopped = True
        self.healthy = False
        if self.p and self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(5)
            except subprocess.TimeoutExpired:
                self.p.kill()

    def status(self):
        cpu = mem = None
        if self.p and self.p.poll() is None:
            try:
                import psutil
                # On Windows a venv's python.exe is a launcher that starts the real interpreter as a child, so measure
                # the whole process tree. Process objects are kept between calls because cpu_percent() compares
                # against the previous call on the same object (a fresh object always reports 0).
                cache = self.__dict__.setdefault("_ps", {})
                root = cache.get(self.p.pid) or cache.setdefault(self.p.pid, psutil.Process(self.p.pid))
                procs = [root] + root.children(recursive=True)
                cpu = mem = 0.0
                for pr in procs:
                    pr = cache.setdefault(pr.pid, pr)
                    try:
                        cpu += pr.cpu_percent(interval=None)
                        mem += pr.memory_info().rss / 1e6
                    except psutil.Error:
                        cache.pop(pr.pid, None)
                cpu, mem = round(cpu / (psutil.cpu_count() or 1), 1), round(mem, 1)
            except Exception:
                pass
        now = time.time()
        while self.restarts and now - self.restarts[0] > 900:
            self.restarts.popleft()
        return {"name": self.name, "port": self.port, "pid": self.p.pid if self.p else None,
                "running": bool(self.p and self.p.poll() is None), "healthy": self.healthy, "stopped": self.stopped,
                "restarts": self.total_restarts, "restarts_15m": len(self.restarts), "cpu": cpu, "memory_mb": mem,
                "revision": f"{self.name}--r{self.revision}", "started_at": self.started_at}


procs: dict[str, Proc] = {}


PROBE_FAILURE_THRESHOLD = 3


def watchdog():
    import httpx
    client = httpx.Client(timeout=2.0)
    while True:
        for pr in list(procs.values()):
            if pr.stopped:
                continue
            if pr.p.poll() is not None:  # crashed -> restart (like a container restart)
                pr.total_restarts += 1
                pr.restarts.append(time.time())
                pr.healthy = False
                pr.start()
                continue
            # Like a Container Apps probe with failureThreshold=3: one slow /health (e.g. a CPU spike) must not mark the
            # replica unhealthy and page Sev1 (post-incident review of drill 1, action 1).
            try:
                ok = client.get(f"http://127.0.0.1:{pr.port}/health").status_code == 200
            except Exception:
                ok = False
            if ok:
                pr.healthy, pr.fails = True, 0
            else:
                pr.fails += 1
                if pr.fails >= PROBE_FAILURE_THRESHOLD and time.time() - pr.started_at > 20:
                    pr.healthy = False
        time.sleep(3)


def control_api():
    from fastapi import FastAPI, HTTPException
    import uvicorn
    app = FastAPI(title="Local supervisor (Container Apps stand-in)")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/status")
    def status():
        return {"processes": [p.status() for p in procs.values()], "ts": time.time()}

    @app.post("/stop/{name}")
    def stop(name: str):
        if name not in procs or name in ("gateway", "telemetry", "broker"):
            raise HTTPException(400, "unknown or protected component")
        procs[name].stop()
        return procs[name].status()

    @app.post("/start/{name}")
    def start(name: str):
        if name not in procs:
            raise HTTPException(404, "unknown component")
        pr = procs[name]
        if pr.p and pr.p.poll() is None:
            return pr.status()
        pr.revision += 1
        pr.start()
        return pr.status()

    @app.post("/restart/{name}")
    def restart(name: str):
        if name not in procs:
            raise HTTPException(404, "unknown component")
        pr = procs[name]
        pr.stop()
        pr.revision += 1
        pr.start()
        return pr.status()

    uvicorn.run(app, host="127.0.0.1", port=PORTS["supervisor"], log_level="warning")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="delete .data (databases, telemetry) before start")
    ap.add_argument("--only", nargs="*", help="start only these components")
    args = ap.parse_args()
    if args.reset and (ROOT / ".data").exists():
        shutil.rmtree(ROOT / ".data")
    if not (ROOT / "data" / "seed" / "users.json").exists():
        subprocess.run([sys.executable, str(ROOT / "data" / "generate_synthetic.py")], check=True)
    for name, module in COMPONENTS:
        if args.only and name not in args.only:
            continue
        mod_file = ROOT / (module.split(":")[0].replace(".", "/") + ".py")
        if not mod_file.exists():
            print(f"  skip {name} (not built)")
            continue
        pr = Proc(name, module)
        procs[name] = pr
        pr.start()
        print(f"  started {name:<26} :{pr.port}")
        time.sleep(0.15)
    threading.Thread(target=watchdog, daemon=True).start()
    print("\nSmart Hospital Platform is starting. Web UI: http://localhost:8000   Supervisor: http://localhost:8099/status")
    print("Logs: .data/logs/<component>.log   Stop with Ctrl+C\n")
    try:
        control_api()
    finally:
        for p in procs.values():
            p.stop()


if __name__ == "__main__":
    main()
