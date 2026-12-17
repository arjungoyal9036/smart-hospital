#!/usr/bin/env bash
# Smart Hospital - idempotent Azure deployment (Phase 2 + Phase 10).
#
#   ./infra/scripts/deploy.sh                 # foundation + build all images + roll out
#   ./infra/scripts/deploy.sh --full          # also re-apply the full Bicep (apps + alerts) instead of `containerapp update`
#   ./infra/scripts/deploy.sh --only "appointment-service gateway"
#   ./infra/scripts/deploy.sh --skip-build    # reuse images already tagged with the current sha
#
# Env overrides: RG, LOC, IMAGE_TAG, SMOKE_USER, SMOKE_PASSWORD.
# Requires: az CLI (logged in), git, python3 (or python).  Safe to re-run.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

RG="${RG:-rg-smarthospital-dev}"
LOC="${LOC:-centralindia}"
IMAGE_TAG="${IMAGE_TAG:-$(git rev-parse --short=12 HEAD 2>/dev/null || date -u +%Y%m%d%H%M)}"   # works outside git too
FULL=false; SKIP_BUILD=false; ONLY=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --full) FULL=true ;;
    --skip-build) SKIP_BUILD=true ;;
    --only) ONLY="$2"; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

PY="${PY:-}"
if [[ -z "$PY" ]]; then   # first interpreter that really runs (skips the Windows "python3" store alias)
  for c in python3 python py; do command -v "$c" >/dev/null && "$c" -c '' 2>/dev/null && { PY="$c"; break; }; done
fi
[[ -n "$PY" ]] || { echo "python is required" >&2; exit 2; }
log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
gen_secret() { "$PY" -c 'import secrets; print(secrets.token_urlsafe(36).replace("-","A").replace("_","b"))'; }

mapfile -t COMPONENTS < <(grep -v '^#' infra/scripts/components.txt | grep -v '^$')
selected() { [[ -z "$ONLY" ]] || [[ " $ONLY " == *" $1 "* ]]; }

log "Resource group $RG ($LOC)"
if az group show -n "$RG" -o none 2>/dev/null; then
  LOC=$(az group show -n "$RG" --query location -o tsv)   # existing group: deploy in its region, leave its tags alone
  echo "Using existing resource group $RG in $LOC"
else
  az group create -n "$RG" -l "$LOC" --tags project=smart-hospital data=synthetic-only -o none
fi

# ---- secrets: reuse what is already in Key Vault, generate only on first run -------------
KV=$(az keyvault list -g "$RG" --query "[?starts_with(name,'kv-smarthosp')].name | [0]" -o tsv 2>/dev/null || true)
read_secret() { [[ -n "$KV" ]] && az keyvault secret show --vault-name "$KV" -n "$1" --query value -o tsv 2>/dev/null || true; }
PG_PASSWORD="$(read_secret pg-admin-password)";       PG_PASSWORD="${PG_PASSWORD:-$(gen_secret)}"
JWT_SECRET="$(read_secret jwt-secret)";               JWT_SECRET="${JWT_SECRET:-$(gen_secret)}"
HMAC_KEY="$(read_secret patient-ref-hmac-key)";       HMAC_KEY="${HMAC_KEY:-$(gen_secret)}"

DEPLOYER_ID=$(az ad signed-in-user show --query id -o tsv 2>/dev/null || true)
DEPLOYER_TYPE=User
if [[ -z "$DEPLOYER_ID" ]]; then   # running as a service principal (CI)
  DEPLOYER_ID=$(az ad sp show --id "$(az account show --query user.name -o tsv)" --query id -o tsv 2>/dev/null || true)
  DEPLOYER_TYPE=ServicePrincipal
fi

# Secrets go through a temporary parameters file (never on the command line / in shell history).
SECRET_PARAMS=$(mktemp); chmod 600 "$SECRET_PARAMS"; trap 'rm -f "$SECRET_PARAMS"' EXIT
# Git Bash on Windows: az is a Windows program and needs a Windows path for the @file argument
SECRET_PARAMS_ARG="$SECRET_PARAMS"; command -v cygpath >/dev/null && SECRET_PARAMS_ARG=$(cygpath -m "$SECRET_PARAMS")
cat > "$SECRET_PARAMS" <<JSON
{ "\$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
  "contentVersion": "1.0.0.0",
  "parameters": {
    "pgAdminPassword": { "value": "$PG_PASSWORD" },
    "jwtSecret": { "value": "$JWT_SECRET" },
    "patientRefHmacKey": { "value": "$HMAC_KEY" },
    "deployerPrincipalId": { "value": "$DEPLOYER_ID" },
    "deployerPrincipalType": { "value": "$DEPLOYER_TYPE" } } }
JSON

# Service Bus / API Management need their resource providers registered on the subscription. Lab subscriptions
# sometimes lack them and the deployer cannot register them (needs subscription scope): then the platform broker
# runs as a container app and the gateway is the public entry point. Override with USE_SERVICEBUS / USE_APIM.
registered() { [[ "$(az provider show -n "$1" --query registrationState -o tsv 2>/dev/null)" == "Registered" ]]; }
if [[ -z "${USE_SERVICEBUS:-}" ]]; then registered Microsoft.ServiceBus && USE_SERVICEBUS=true || USE_SERVICEBUS=false; fi
if [[ -z "${USE_APIM:-}" ]]; then registered Microsoft.ApiManagement && USE_APIM=true || USE_APIM=false; fi
log "Service Bus: $USE_SERVICEBUS   API Management: $USE_APIM"

bicep_deploy() { # name deployApps
  az deployment group create -g "$RG" -n "$1" \
    -f infra/bicep/main.bicep \
    -p @infra/bicep/main.parameters.json -p @"$SECRET_PARAMS_ARG" \
    -p location="$LOC" deployApps="$2" imageTag="$IMAGE_TAG" useServiceBus="$USE_SERVICEBUS" useApim="$USE_APIM" -o none
}
out() { az deployment group show -g "$RG" -n sh-foundation --query "properties.outputs.$1.value" -o tsv; }

# ---- 1. foundation ---------------------------------------------------------------------
log "Stage 1/4: foundation (Bicep, deployApps=false)"
bicep_deploy sh-foundation false
ACR=$(out acrName)
log "ACR=$ACR  KV=$(out keyVaultName)  SB=$(out serviceBusNamespace)"

# ---- 2. images -------------------------------------------------------------------------
if ! $SKIP_BUILD; then
  log "Stage 2/4: az acr build (tag $IMAGE_TAG)"
  for c in "${COMPONENTS[@]}"; do
    IFS='|' read -r name dockerfile <<<"$c"
    selected "$name" || continue
    [[ "$name" == broker && "$USE_SERVICEBUS" == true ]] && continue   # broker image only needed without Service Bus
    echo "-- $name"
    az acr build -r "$ACR" -t "$name:$IMAGE_TAG" -t "$name:latest" -f "$dockerfile" . --no-logs -o none
  done
fi

# ---- 3. migrations ---------------------------------------------------------------------
if [[ -f scripts/migrate.py ]]; then
  log "Stage 3/4: database migrations"
  "$PY" scripts/migrate.py --env azure --resource-group "$RG" || { echo "migrations failed" >&2; exit 1; }
fi

# ---- 4. roll out -----------------------------------------------------------------------
if $FULL || ! az containerapp show -g "$RG" -n gateway -o none 2>/dev/null; then
  log "Stage 4/4: container apps + alerts via Bicep (deployApps=true)"
  bicep_deploy sh-apps true
else
  log "Stage 4/4: new revisions via az containerapp update"
  SUFFIX="r$(date -u +%m%d%H%M)-${IMAGE_TAG:0:7}"
  for c in "${COMPONENTS[@]}"; do
    IFS='|' read -r name _ <<<"$c"
    selected "$name" || continue
    [[ "$name" == broker && "$USE_SERVICEBUS" == true ]] && continue
    echo "-- $name -> $SUFFIX"
    az containerapp update -g "$RG" -n "$name" \
      --image "$ACR.azurecr.io/$name:$IMAGE_TAG" --revision-suffix "$SUFFIX" -o none
    # Multiple-revision mode: send all traffic to the newest revision once it is healthy.
    az containerapp ingress traffic set -g "$RG" -n "$name" --revision-weight latest=100 -o none
  done
fi

GATEWAY_URL=$(out gatewayUrl); APIM_URL=$(out apimUrl)
log "Smoke test"
GATEWAY_URL="$GATEWAY_URL" bash infra/scripts/smoke-test.sh "$GATEWAY_URL"
if [[ -n "$APIM_URL" ]]; then
  MODE=apim bash infra/scripts/smoke-test.sh "$APIM_URL" || echo "WARN: smoke test through APIM failed (check policy / named values)"
else
  echo "API Management not deployed (provider not registered); the gateway is the entry point"
fi

log "Done. Gateway: $GATEWAY_URL   APIM: $APIM_URL"
