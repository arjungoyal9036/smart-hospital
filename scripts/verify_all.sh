#!/usr/bin/env bash
# Runs every local verification against a running platform and leaves the evidence in docs/evidence/.
#   python scripts/run_local.py --reset   (in another terminal), then:  bash scripts/verify_all.sh
# Order matters: end-to-end scenarios first (they create the events the contract test checks), drills last.
set -u
cd "$(dirname "$0")/.."
PY="${PY:-python}"
step() { echo; echo "=== $* ==="; }
step "end-to-end scenarios 1-5";         $PY tests/e2e/scenarios.py
step "unit + contract tests";            $PY -m pytest tests/unit tests/contract -q -p no:warnings --junitxml=docs/evidence/junit-unit-contract.xml
step "integration + acceptance (live)";  $PY -m pytest tests/integration -q -p no:warnings --junitxml=docs/evidence/junit-integration.xml
step "agent evaluation";                 $PY agents/evaluation/run_eval.py && $PY scripts/gen_eval_tables.py
if [ "${WITH_DRILLS:-0}" = "1" ]; then
  step "incident drills";                $PY scripts/drill.py all; $PY scripts/alert_coverage.py; $PY scripts/gen_drill_report.py
fi
if [ "${WITH_LOAD:-0}" = "1" ]; then
  step "load test (200 users, 10 min, restart at 5 min)"; $PY tests/load/load_test.py --users 200 --seconds 600 --think 1 3 --kill 300
fi
