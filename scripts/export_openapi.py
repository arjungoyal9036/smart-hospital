"""Export the OpenAPI document of every service, agent and the gateway to docs/api/<component>.openapi.json
(submission item: OpenAPI documentation for all services). Runs offline: each app is imported in a fresh
interpreter with a throw-away data directory, so nothing needs to be running.

    python scripts/export_openapi.py"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "api"
MODULES = {
    "gateway": "gateway.main",
    **{f"{s.replace('_', '-')}-service": f"services.{s}.app.main" for s in
       ("identity", "patient", "doctor_staff", "appointment", "emr", "lab", "pharmacy", "billing", "bed_ward", "notification")},
    "mcp-servers": "agents.mcp_servers.main",
    **{f"{a.replace('_', '-')}-agent": f"agents.{a}.main" for a in
       ("orchestrator", "concierge", "triage", "clinical_docs", "lab_results", "pharmacy_safety", "billing_insurance", "operations")},
}
CODE = "import json,sys; sys.path.insert(0, sys.argv[2]); m=__import__(sys.argv[1], fromlist=['app']); print(json.dumps(m.app.openapi()))"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    index = ["# API reference", "", "OpenAPI 3 documents exported from the running code by `scripts/export_openapi.py`.",
             "Every business API is versioned under `/v1`; the gateway (APIM in Azure) exposes them as `/api/<api>/...`.", "",
             "| Component | Title | Version | Paths | File |", "|---|---|---|---|---|"]
    env = {**os.environ, "SH_DATA_DIR": tempfile.mkdtemp(prefix="sh-openapi-"), "TELEMETRY_DISABLED": "1", "SH_NO_BACKGROUND": "1"}
    failed = []
    for name, mod in MODULES.items():
        r = subprocess.run([sys.executable, "-c", CODE, mod, str(ROOT)], capture_output=True, text=True, env=env, cwd=ROOT, timeout=120)
        if r.returncode != 0:
            failed.append(name)
            print(f"FAILED {name}: {r.stderr.strip().splitlines()[-1] if r.stderr else ''}")
            continue
        spec = json.loads(r.stdout.strip().splitlines()[-1])
        (OUT / f"{name}.openapi.json").write_text(json.dumps(spec, indent=2))
        index.append(f"| {name} | {spec['info']['title']} | {spec['info']['version']} | {len(spec['paths'])} | [{name}.openapi.json]({name}.openapi.json) |")
        print(f"{name}: {len(spec['paths'])} paths")
    (OUT / "README.md").write_text("\n".join(index) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
