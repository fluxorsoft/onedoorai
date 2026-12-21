#!/usr/bin/env bash
# Once per subscription and platform name: what the platform's Terraform needs before its first plan, in the shared
# resource group (<name>-shared, made by the subscription's owner at setup):
#   - the state account <name>st<8 hex> (Entra ID only, versioned, TLS 1.2) with its container tfstate: the platform's
#     state (platform.tfstate) and the config step's (config.tfstate, written by the runner job)
#   - the registry <name>acr<8 hex> (Premium: reached privately by the apps; no admin user), for the door, the runner,
#     the dashboard and the sign-in proxy
# The 8 hex come from the subscription's ID, so the names are the same on every run and differ between subscriptions.
# The build identity gives itself the data roles it needs on both (it may give those roles only: setup).
#
#   AZURE_SUBSCRIPTION_ID=<id> NAME=onedoorai REGION=swedencentral clouds/azure/scripts/bootstrap.sh
#
# Safe to run again: what exists is kept. Prints the two names for deploy.sh (STATE_ACCOUNT, REGISTRY).
set -euo pipefail
NAME=${NAME:-onedoorai}
REGION=${REGION:-swedencentral}
SUB=${AZURE_SUBSCRIPTION_ID:?AZURE_SUBSCRIPTION_ID: the subscription to use (every az call names it)}
RG=${SHARED_GROUP:-$NAME-shared}
HEX=$(printf '%s' "$SUB" | sha256sum | cut -c1-8)
STATE="${NAME}st${HEX}"
ACR="${NAME}acr${HEX}"
# az and Python on Windows end their lines with CR (stripped here), and Git Bash rewrites /subscriptions/... arguments
# as Windows paths (MSYS_NO_PATHCONV): both off, so every value is the same as on Linux
az() { MSYS_NO_PATHCONV=1 command az "$@" | tr -d '\r'; }
say() { printf '{"message": "bootstrap", "step": "%s", "name": "%s"}\n' "$1" "$2"; }
# the signed-in identity's object ID and kind, from its own token (no directory read needed)
read -r oid kind <<< "$(az account get-access-token --subscription "$SUB" --query accessToken -o tsv | python3 -c '
import base64, json, sys
p = sys.stdin.read().strip().split(".")[1]
c = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
print(c["oid"], "ServicePrincipal" if c.get("idtyp") == "app" else "User")' | tr -d '\r')"

if ! az storage account show -n "$STATE" -g "$RG" --subscription "$SUB" >/dev/null 2>&1; then
  az storage account create -n "$STATE" -g "$RG" --subscription "$SUB" -l "$REGION" --sku Standard_ZRS --kind StorageV2 \
    --min-tls-version TLS1_2 --allow-blob-public-access false --allow-shared-key-access false \
    --default-action Allow --tags "project=$NAME" >/dev/null
  say "state account made" "$STATE"
fi
az storage account blob-service-properties update -n "$STATE" -g "$RG" --subscription "$SUB" --enable-versioning true \
  --enable-delete-retention true --delete-retention-days 14 >/dev/null
sid=$(az storage account show -n "$STATE" -g "$RG" --subscription "$SUB" --query id -o tsv)
az role assignment create --assignee-object-id "$oid" --assignee-principal-type "$kind" \
  --role "Storage Blob Data Contributor" --scope "$sid" --subscription "$SUB" >/dev/null
for _ in $(seq 1 30); do # a new role takes a minute or two to reach the storage service
  az storage container create -n tfstate --account-name "$STATE" --auth-mode login --subscription "$SUB" >/dev/null 2>&1 && break
  sleep 10
done
az storage container show -n tfstate --account-name "$STATE" --auth-mode login --subscription "$SUB" >/dev/null
say "state account ready" "$STATE"

if ! az acr show -n "$ACR" -g "$RG" --subscription "$SUB" >/dev/null 2>&1; then
  az acr create -n "$ACR" -g "$RG" --subscription "$SUB" -l "$REGION" --sku "${REGISTRY_SKU:-Premium}" --admin-enabled false \
    --tags "project=$NAME" >/dev/null
  say "registry made" "$ACR"
fi
aid=$(az acr show -n "$ACR" -g "$RG" --subscription "$SUB" --query id -o tsv)
az role assignment create --assignee-object-id "$oid" --assignee-principal-type "$kind" \
  --role AcrPush --scope "$aid" --subscription "$SUB" >/dev/null
echo "{\"message\": \"bootstrap\", \"state_account\": \"$STATE\", \"registry\": \"$ACR\"}"
