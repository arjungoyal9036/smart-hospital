"""Idempotent schema bootstrap (database per service) - stage 3 of deploy.sh / deploy.ps1 / deploy.yml.

For every component that owns a database, the SQLAlchemy models are imported and
`Base.metadata.create_all()` is run against that component's DATABASE_URL. create_all only creates
missing tables (CREATE TABLE IF NOT EXISTS semantics), so the step is safe to re-run on every deploy;
it never alters or drops existing tables (column changes need a hand-written migration).

    python scripts/migrate.py --env local                       # SQLite files under SH_DATA_DIR (.data/)
    python scripts/migrate.py --env local --dry-run             # show what would run, touch nothing
    python scripts/migrate.py --env azure --resource-group RG   # URLs from Key Vault secrets db-url-<db>
    python scripts/migrate.py --env azure --resource-group RG --components '["lab-service","gateway"]'

Azure: the database URLs are the Key Vault secrets `db-url-<db>` written by main.bicep (`db-url-doctor-staff`,
`db-url-agents`, ...). They are read with the az CLI (`az keyvault secret show`), so the caller must be
logged in (azure/login in CI) and hold "Key Vault Secrets User" on the vault (main.bicep grants it to the
deployer). The vault is found in the resource group (name starts with kv-smarthosp) unless --key-vault is
given. Database URLs are never printed (passwords masked).

Each component is migrated in its own child process so that its DATABASE_URL and module state are isolated
(importing a service module builds its engine from DATABASE_URL at import time). Importing does not start
the web server, consumers or the outbox relay - those start in the FastAPI start-up hooks.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# component (container app name) -> (python module holding `Base`, database name)
COMPONENTS: dict[str, tuple[str, str]] = {
    "identity-service": ("services.identity.app.main", "identity"),
    "patient-service": ("services.patient.app.main", "patient"),
    "doctor-staff-service": ("services.doctor_staff.app.main", "doctor_staff"),
    "appointment-service": ("services.appointment.app.main", "appointment"),
    "emr-service": ("services.emr.app.main", "emr"),
    "lab-service": ("services.lab.app.main", "lab"),
    "pharmacy-service": ("services.pharmacy.app.main", "pharmacy"),
    "billing-service": ("services.billing.app.main", "billing"),
    "bed-ward-service": ("services.bed_ward.app.main", "bed_ward"),
    "notification-service": ("services.notification.app.main", "notification"),
    # agents share the `agents` database; each agent owns its own tables in it
    "orchestrator-agent": ("agents.orchestrator.main", "agents"),
    "concierge-agent": ("agents.concierge.main", "agents"),
    "lab-results-agent": ("agents.lab_results.main", "agents"),
    "pharmacy-safety-agent": ("agents.pharmacy_safety.main", "agents"),
    "operations-agent": ("agents.operations.main", "agents"),
}


class MigrateError(RuntimeError):
    pass


def mask(url: str) -> str:
    return re.sub(r"(://[^:/@]+):[^@]*@", r"\1:***@", url)


def parse_components(raw: str | None) -> list[str]:
    """--components accepts a JSON array (deploy.yml passes the paths-filter output) or a comma/space list.
    Components without a database (gateway, broker, mcp-servers, stateless agents) are ignored."""
    if not raw or not raw.strip():
        return list(COMPONENTS)
    raw = raw.strip()
    try:
        names = json.loads(raw) if raw.startswith("[") else re.split(r"[,\s]+", raw)
    except json.JSONDecodeError as exc:
        raise MigrateError(f"--components is not valid JSON: {exc}") from exc
    unknown = [n for n in names if n and n not in COMPONENTS]
    if unknown:
        print(f"   (no database, skipped: {', '.join(unknown)})")
    return [n for n in names if n in COMPONENTS]


# ---------------------------------------------------------------- database URL resolution
def _az(*args: str) -> str:
    az = shutil.which("az") or shutil.which("az.cmd")
    if not az:
        raise MigrateError("--env azure needs the Azure CLI (az) on PATH")
    p = subprocess.run([az, *args], capture_output=True, text=True)
    if p.returncode != 0:
        err = (p.stderr or "").strip().splitlines()
        raise MigrateError(f"az {' '.join(args[:3])} ... failed: {err[-1] if err else 'exit ' + str(p.returncode)}")
    return p.stdout.strip()


def find_key_vault(resource_group: str) -> str:
    name = _az("keyvault", "list", "-g", resource_group,
               "--query", "[?starts_with(name,'kv-smarthosp')].name | [0]", "-o", "tsv")
    if not name:
        raise MigrateError(f"no Key Vault named kv-smarthosp* in resource group {resource_group} "
                           "(run the foundation stage first, or pass --key-vault)")
    return name


def azure_url(vault: str, db: str) -> str:
    secret = f"db-url-{db.replace('_', '-')}"
    try:
        url = _az("keyvault", "secret", "show", "--vault-name", vault, "-n", secret, "--query", "value", "-o", "tsv")
    except MigrateError as exc:
        raise MigrateError(f"cannot read secret {secret} from {vault} (needs Key Vault Secrets User): {exc}") from exc
    if not url:
        raise MigrateError(f"secret {secret} in {vault} is empty")
    return url


def local_url(component: str) -> str:
    sys.path.insert(0, str(ROOT))
    from common.config import database_url  # local default: one SQLite file per component under SH_DATA_DIR
    return database_url(component)  # same call the component makes (common.db.Database(SERVICE))


# ---------------------------------------------------------------- one component (child process)
def migrate_one(module: str) -> int:
    """Runs in the child: import the models and create missing tables on DATABASE_URL."""
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    from sqlalchemy import create_engine, inspect

    engine = create_engine(os.environ["DATABASE_URL"])
    before = set(inspect(engine).get_table_names())  # before the import: the module creates its tables too
    mod = importlib.import_module(module)
    base = getattr(mod, "Base", None)
    if base is None:
        print(f"   {module}: no SQLAlchemy Base - nothing to do")
        return 0
    base.metadata.create_all(engine, checkfirst=True)
    after = set(inspect(engine).get_table_names())
    owned = sorted(base.metadata.tables)
    created = sorted(set(owned) & (after - before))
    print(f"   {module}: {len(owned)} tables ok" + (f", created {', '.join(created)}" if created else ", none created"))
    engine.dispose()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--env", choices=["local", "azure"], default="local")
    ap.add_argument("--resource-group", "-g", default=os.getenv("RG"))
    ap.add_argument("--key-vault", help="Key Vault name (default: kv-smarthosp* in the resource group)")
    ap.add_argument("--components", help="JSON array or comma list of component names (default: all with a database)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan; no database or Key Vault access")
    ap.add_argument("--one", help=argparse.SUPPRESS)  # internal: child process entry point
    a = ap.parse_args()

    if a.one:
        return migrate_one(a.one)

    try:
        targets = parse_components(a.components)
        if not targets:
            print("migrate: no component with a database selected - nothing to do")
            return 0
        vault = None
        if a.env == "azure":
            if not a.resource_group and not a.key_vault:
                raise MigrateError("--env azure needs --resource-group (or RG) or --key-vault")
            if not a.dry_run:
                vault = a.key_vault or find_key_vault(a.resource_group)
        print(f"migrate: env={a.env} components={len(targets)}" + (f" key_vault={vault}" if vault else "")
              + (" (dry run)" if a.dry_run else ""))
        failed = []
        for comp in targets:
            module, db = COMPONENTS[comp]
            if a.env == "azure":
                secret = f"db-url-{db.replace('_', '-')}"
                if a.dry_run:
                    print(f"-- {comp}: would import {module} and create_all on Key Vault secret {secret}")
                    continue
                url = azure_url(vault, db)
            else:
                url = local_url(comp)
                if a.dry_run:
                    print(f"-- {comp}: would import {module} and create_all on {mask(url)}")
                    continue
            print(f"-- {comp} -> {mask(url)}")
            child_env = {**os.environ, "DATABASE_URL": url, "TELEMETRY_DISABLED": "1", "SERVICE_NAME": comp,
                         "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")}
            p = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--one", module], cwd=ROOT,
                               env=child_env, capture_output=True, text=True)
            out = "\n".join(line for line in p.stdout.splitlines() if line.startswith("   "))
            if out:
                print(out)
            if p.returncode != 0:
                tail = (p.stderr or p.stdout).strip().splitlines()[-5:]
                print(f"   FAILED ({p.returncode}): " + "\n   ".join(mask(t) for t in tail), file=sys.stderr)
                failed.append(comp)
        if failed:
            print(f"migrate: FAILED for {', '.join(failed)}", file=sys.stderr)
            return 1
        print("migrate: done")
        return 0
    except MigrateError as exc:
        print(f"migrate: ERROR {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
