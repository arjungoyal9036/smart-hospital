"""Test configuration.

* unit / contract (static) tests run in-process with an isolated data directory and telemetry shipping off;
* tests marked `live` (integration, security, concurrency, e2e) need the platform running
  (python scripts/run_local.py) and are skipped automatically when the gateway is not reachable."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SH_DATA_DIR", tempfile.mkdtemp(prefix="sh-test-"))
os.environ.setdefault("TELEMETRY_DISABLED", "1")

import httpx  # noqa: E402
import pytest  # noqa: E402

GATEWAY = os.getenv("SH_GATEWAY", "http://127.0.0.1:8000")  # 127.0.0.1: avoids the Windows IPv6 localhost delay


def _platform_up() -> bool:
    try:
        return httpx.get(GATEWAY + "/health", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def pytest_collection_modifyitems(config, items):
    if _platform_up():
        return
    skip = pytest.mark.skip(reason="platform not running (start it with: python scripts/run_local.py)")
    for item in items:
        if "live" in item.keywords or "e2e" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def gw():
    """Authenticated gateway client factory: gw(user).get('/appointment/...')."""
    clients = {}

    def make(user: str) -> httpx.Client:
        if user not in clients:
            r = httpx.post(f"{GATEWAY}/api/identity/auth/login", json={"username": user, "password": os.getenv("SH_PASSWORD", "CityCare@2026")})
            r.raise_for_status()
            clients[user] = httpx.Client(base_url=GATEWAY + "/api", timeout=30,
                                         headers={"authorization": "Bearer " + r.json()["access_token"]})
        return clients[user]
    return make
