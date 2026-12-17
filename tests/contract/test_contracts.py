"""Contract tests.

* Event contracts: every schema in events/schemas is a valid JSON Schema; every event type used in the
  topology has a schema; every event actually written to a producer's outbox (local run) validates against
  the envelope schema and its data schema - producers cannot drift from what consumers expect.
* API contracts: every exported OpenAPI document has health/readiness probes and versioned /v1 paths, and
  the gateway route map points only at services that exist."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / "events" / "schemas"
TOPO = json.loads((ROOT / "events" / "topology.json").read_text())
PRODUCER_DBS = {"patient.db", "appointment.db", "emr.db", "lab.db", "pharmacy.db", "billing.db", "bed_ward.db"}


def schema(name):
    return json.loads((SCHEMAS / name).read_text())


def test_all_schemas_are_valid_json_schema():
    files = list(SCHEMAS.glob("*.schema.json"))
    assert len(files) >= 19
    for f in files:
        Draft202012Validator.check_schema(json.loads(f.read_text()))


def test_every_subscribed_event_has_a_schema():
    used = {et for t in TOPO["topics"].values() for subs in t["subscriptions"].values() for et in (subs if isinstance(subs, list) else subs["event_types"])}
    missing = [et for et in used if not (SCHEMAS / f"{et}.v1.schema.json").exists()]
    assert not missing, missing


def _outbox_events():
    data = ROOT / ".data"
    out = []
    for db in PRODUCER_DBS:
        p = data / db
        if p.exists():
            con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
            try:
                out += [json.loads(r[0]) for r in con.execute("SELECT payload FROM outbox ORDER BY rowid DESC LIMIT 300")]
            except sqlite3.OperationalError:
                pass
    return out


def test_real_events_match_their_contracts():
    events = _outbox_events()
    if not events:
        pytest.skip("no local events yet - run the platform and tests/e2e/scenarios.py first")
    env_v = Draft202012Validator(schema("envelope.schema.json"))
    seen, problems = set(), []
    for e in events:
        for err in env_v.iter_errors(e):
            problems.append(f"{e.get('event_type')} envelope: {err.message}")
        f = SCHEMAS / f"{e['event_type']}.v1.schema.json"
        for err in Draft202012Validator(json.loads(f.read_text())).iter_errors(e["data"]):
            problems.append(f"{e['event_type']}.data: {err.message}")
        seen.add(e["event_type"])
    assert not problems, problems[:10]
    assert len(seen) >= 10, f"only {sorted(seen)} exercised"


def test_events_carry_no_personal_data():
    banned = {"first_name", "last_name", "name", "phone", "email", "address", "dob", "notes", "text", "complaint", "diagnosis"}
    for e in _outbox_events():
        assert not banned & set(e["data"]), (e["event_type"], banned & set(e["data"]))


API = ROOT / "docs" / "api"


@pytest.mark.skipif(not API.exists(), reason="run scripts/export_openapi.py first")
def test_openapi_documents_have_probes_and_versioned_paths():
    docs = {f.name.split(".")[0]: json.loads(f.read_text()) for f in API.glob("*.openapi.json")}
    assert len(docs) >= 20
    for name, d in docs.items():
        paths = set(d["paths"])
        if name.endswith("-service"):
            assert {"/health", "/ready"} <= paths, name
            assert any(p.startswith("/v1/") for p in paths), name
        if name.endswith("-agent") and name != "orchestrator-agent":
            assert "/.well-known/agent.json" in paths and "/a2a" in paths, name


def test_gateway_routes_target_known_components():
    import gateway.main as g
    from common.config import PORTS
    for api, component in g.ROUTES.items():
        assert component in PORTS, (api, component)
