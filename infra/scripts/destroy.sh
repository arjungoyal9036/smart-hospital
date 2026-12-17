#!/usr/bin/env bash
# Smart Hospital - remove the whole environment (training cost control).
#   ./infra/scripts/destroy.sh [--yes]
# Deletes the resource group, then purges soft-deleted Key Vault, Azure OpenAI and APIM
# so that the next deploy can reuse the same names.
set -euo pipefail
RG="${RG:-rg-smarthospital-dev}"

if [[ "${1:-}" != "--yes" ]]; then
  read -r -p "Delete resource group $RG and purge soft-deleted resources? [y/N] " ans
  [[ "$ans" =~ ^[yY]$ ]] || { echo "aborted"; exit 1; }
fi

if ! az group show -n "$RG" -o none 2>/dev/null; then
  echo "Resource group $RG does not exist"; exit 0
fi

# Safety: only ever delete a group that deploy.sh created for this project. A shared group (other teams' resources)
# must never be deleted wholesale; remove this project's resources from it by hand instead.
TAG=$(az group show -n "$RG" --query "tags.project" -o tsv 2>/dev/null || true)
OTHERS=$(az resource list -g "$RG" --query "length([?!(tags.project=='smart-hospital')])" -o tsv 2>/dev/null || echo 0)
if [[ "$TAG" != "smart-hospital" ]]; then
  echo "REFUSING: $RG is not tagged project=smart-hospital, so it was not created by deploy.sh." >&2; exit 3
fi
if [[ "${OTHERS:-0}" != "0" && "${FORCE_SHARED:-}" != "yes" ]]; then
  echo "REFUSING: $RG holds $OTHERS resource(s) not tagged project=smart-hospital (set FORCE_SHARED=yes only if you are sure)." >&2; exit 3
fi
LOC=$(az group show -n "$RG" --query location -o tsv)
KVS=$(az keyvault list -g "$RG" --query "[].name" -o tsv)
AOAI=$(az cognitiveservices account list -g "$RG" --query "[].{n:name,l:location}" -o tsv)
APIMS=$(az apim list -g "$RG" --query "[].name" -o tsv 2>/dev/null || true)

echo "Deleting resource group $RG ..."
az group delete -n "$RG" --yes

for kv in $KVS; do
  echo "Purging Key Vault $kv"; az keyvault purge -n "$kv" -o none || true
done
while read -r name loc; do
  [[ -z "$name" ]] && continue
  echo "Purging Cognitive Services account $name"
  az cognitiveservices account purge -g "$RG" -n "$name" -l "$loc" -o none || true
done <<<"$AOAI"
for a in $APIMS; do
  echo "Purging APIM $a"; az apim deletedservice purge --service-name "$a" --location "$LOC" -o none || true
done
echo "Environment removed."
