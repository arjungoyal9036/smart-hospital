#!/usr/bin/env bash
# Smart Hospital smoke test (through the public entry point):
#   health -> synthetic availability target -> login -> protected API without token (401) -> /auth/me with
#   token (200) -> search slots.
#
#   infra/scripts/smoke-test.sh http://localhost:8000              # local platform / docker compose (gateway)
#   infra/scripts/smoke-test.sh https://gateway.<env>.azurecontainerapps.io
#   MODE=apim infra/scripts/smoke-test.sh https://apim-xxx.azure-api.net
#
# Paths: gateway mode uses the gateway's /api/<api>/<path> routes (-> <service>/v1/<path>); APIM mode uses the
# per-API prefixes /<api>/<path> (APIM strips the prefix and forwards to the gateway's /api/<api>/...) and /app/*
# for the gateway itself (see infra/apim/apis.md).
#
# Env: SMOKE_USER / SMOKE_PASSWORD (synthetic seeded user, default reception / CityCare@2026),
#      SMOKE_DEPARTMENT (default general_medicine), RETRIES (default 10).
# Exit code != 0 on any failure (used by CI for automatic rollback).
set -euo pipefail

BASE="${1:-${GATEWAY_URL:-http://localhost:8000}}"; BASE="${BASE%/}"
MODE="${MODE:-gateway}"
USER_NAME="${SMOKE_USER:-reception}"
PASSWORD="${SMOKE_PASSWORD:-CityCare@2026}"
DEPT="${SMOKE_DEPARTMENT:-general_medicine}"
RETRIES="${RETRIES:-10}"
PY="${PY:-}"
if [[ -z "$PY" ]]; then   # first interpreter that really runs (skips the Windows "python3" store alias)
  for c in python3 python py; do command -v "$c" >/dev/null && "$c" -c '' 2>/dev/null && { PY="$c"; break; }; done
fi
[[ -n "$PY" ]] || { echo "python is required" >&2; exit 2; }
CID="c-smoke-$(date +%s)"

if [[ "$MODE" == "apim" ]]; then
  API="$BASE"; HEALTH="$BASE/app/health"; SYNTHETIC="$BASE/app/synthetic/search-slots"
elif [[ "$MODE" == "gateway" ]]; then
  API="$BASE/api"; HEALTH="$BASE/health"; SYNTHETIC="$BASE/synthetic/search-slots"
else
  echo "MODE must be gateway or apim (got $MODE)" >&2; exit 2
fi
LOGIN="$API/identity/auth/login"; ME="$API/identity/auth/me"; SLOTS="$API/appointment/slots"
DATE=$("$PY" -c 'import datetime; print((datetime.date.today()+datetime.timedelta(days=1)).isoformat())')

pass() { printf '  \033[32mPASS\033[0m %s\n' "$*"; }
fail() { printf '  \033[31mFAIL\033[0m %s\n' "$*"; exit 1; }

echo "Smoke test against $BASE (mode=$MODE, correlation_id=$CID)"

# 1. health (retry: new revisions may still be starting)
for i in $(seq 1 "$RETRIES"); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$HEALTH" || true)
  [[ "$code" == "200" ]] && break
  echo "  health attempt $i -> $code"; sleep 6
done
[[ "$code" == "200" ]] && pass "GET health 200" || fail "GET health returned $code"

# 2. synthetic availability-test target (anonymous; readiness of appointment + doctor-staff)
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$SYNTHETIC" || true)
[[ "$code" == "200" ]] && pass "GET synthetic/search-slots 200 (availability test target)" || fail "GET $SYNTHETIC returned $code"

# 3. login
body=$("$PY" -c 'import json,sys; print(json.dumps({"username": sys.argv[1], "password": sys.argv[2]}))' "$USER_NAME" "$PASSWORD")
resp=$(curl -s -w '\n%{http_code}' --max-time 15 -H 'Content-Type: application/json' -H "x-correlation-id: $CID" -d "$body" "$LOGIN" || true)
code=${resp##*$'\n'}; json=${resp%$'\n'*}
[[ "$code" == "200" ]] || fail "POST login returned $code"
TOKEN=$(printf '%s' "$json" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get("access_token",""))')
[[ -n "$TOKEN" ]] && pass "POST login 200, token received" || fail "login response has no access_token"

# 4. unauthenticated call to a protected API must be rejected; the same call with the token must succeed
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "x-correlation-id: $CID" "$ME" || true)
[[ "$code" == "401" ]] && pass "GET identity/auth/me without token -> 401" || fail "expected 401 without token on $ME, got $code"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "Authorization: Bearer $TOKEN" -H "x-correlation-id: $CID" "$ME" || true)
[[ "$code" == "200" ]] && pass "GET identity/auth/me with token -> 200" || fail "GET $ME with token returned $code"

# 5. search slots
code=$(curl -s -o /tmp/sh-slots.$$ -w '%{http_code}' --max-time 15 -H "Authorization: Bearer $TOKEN" -H "x-correlation-id: $CID" \
  "$SLOTS?department=$DEPT&date=$DATE" || true)
[[ "$code" == "200" ]] || fail "GET slots returned $code"
"$PY" -c 'import json,sys; d=json.load(open(sys.argv[1])); n=len(d if isinstance(d,list) else d.get("items", d.get("slots", []))); print(f"  slots returned: {n}")' /tmp/sh-slots.$$ || fail "slots response is not JSON"
rm -f /tmp/sh-slots.$$
pass "GET slots 200"

echo "Smoke test OK (trace it in App Insights with correlation_id=$CID)"
