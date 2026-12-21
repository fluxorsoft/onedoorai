#!/usr/bin/env bash
# Deploys the Azure edition, in order: the images, the platform, LiteLLM's schema, the usage database, the settings and
# keys, then a new door. Run from the repository's root, signed in (az login, and ARM_* for Terraform) as an identity
# that may do all of it (the build identity, or the GitHub deploy identity through deploy-azure.yml). Every az call
# names the subscription.
#
#   AZURE_SUBSCRIPTION_ID=<id> NAME=onedoorai REGION=swedencentral SETTINGS_DIR=settings/azure-example \
#     PLATFORM_TFVARS=platform.tfvars clouds/azure/scripts/deploy.sh [images|plan|platform|tasks|all|upgrade|destroy]
#
#   images     build the door and runner images, push them to the registry, write their digests to /tmp/<name>-images.json;
#              with DASHBOARD=on also the dashboard (the settings and their Git history baked in) and the sign-in proxy
#              (oauth2-proxy, copied from its pinned digest into this registry). A team that keeps its words needs no
#              image of its own: the door's image ships them (onedoorai.words)
#   plan       terraform plan of clouds/azure/platform with the images it runs now: what a deploy would change
#   platform   terraform apply of clouds/azure/platform (state in the bootstrap's account)
#   tasks      migrate, dbinit, then the runner's apply (the config step and the key step), then the doors restart
#   all        the three above
#   destroy    terraform destroy of the platform (the records' account is kept until its retention ends)
#   upgrade    the upgrade lane (needs second_region): new images; the migration, the admin service and the second
#              region's door take the new door image first (canary_door), the key probe and the settings run; only then
#              does the first region's door move. A failure stops the lane with the first region untouched.
#
# After scripts/db_failover.sh, plan, platform, tasks and upgrade refuse until scripts/db_failback.sh has run.
#
# The dashboard (platform variable dashboard): DASHBOARD=on, and DASHBOARD_CLIENT_SECRET (the app registration's client
# secret) on the first deploy or to change it: deploy.sh puts it in the platform's vault itself (the machine must be in
# admin_cidrs), so it is never in a plan or the state.
set -euo pipefail
NAME=${NAME:-onedoorai}
REGION=${REGION:-swedencentral}
SETTINGS_DIR=${SETTINGS_DIR:-settings/azure-example}
WHAT=${1:-all}
SUB=${AZURE_SUBSCRIPTION_ID:?AZURE_SUBSCRIPTION_ID: the subscription to use (every az call names it)}
export AZURE_SUBSCRIPTION_ID ARM_SUBSCRIPTION_ID=$SUB
HEX=$(printf '%s' "$SUB" | sha256sum | cut -c1-8)
STATE=${STATE_ACCOUNT:-${NAME}st${HEX}}
ACR=${REGISTRY:-${NAME}acr${HEX}}
LOGIN="$ACR.azurecr.io"
IMAGES=/tmp/${NAME}-images.json
LITELLM_IMAGE=$(tr -d '\r\n' < gateways/litellm/LITELLM_IMAGE)
# the open edition's sign-in proxy (local/compose.yaml): v7.7.1 by its multi-platform index digest
SIGNIN_IMAGE=quay.io/oauth2-proxy/oauth2-proxy:v7.7.1@sha256:f6a4aa83a27e316114bf79664302b1ffb2cc8ce697fb479273af4feb3fb16fe3
TF="${TERRAFORM:-terraform} -chdir=clouds/azure/platform" # TERRAFORM: another command (a container) where providers cannot run
COSIGN=${COSIGN:-cosign} # another command (a container) where cosign is not installed
PY=$(command -v python3 || command -v python)
# az and Python on Windows end their lines with CR (stripped here), and Git Bash rewrites /subscriptions/... arguments
# as Windows paths (MSYS_NO_PATHCONV): both off, so every value is the same as on Linux
az() { MSYS_NO_PATHCONV=1 command az "$@" | tr -d '\r'; }
say() { printf '{"message": "deploy", %s}\n' "$1"; }
job() { "$PY" clouds/azure/scripts/job.py "$@"; }

# LiteLLM's image is built from only when its signature is BerriAI's release workflow's (as on the other clouds): on
# 21 October 2026 LiteLLM's latest and main-stable tags briefly carried malware.
verify() {
  $COSIGN verify "$LITELLM_IMAGE" \
    --certificate-identity="https://github.com/BerriAI/project-releaser/.github/workflows/release.yml@refs/heads/main" \
    --certificate-oidc-issuer="https://token.actions.githubusercontent.com" >/dev/null
  say "\"step\": \"signature\", \"verified\": true"
}

digest() { docker inspect --format '{{index .RepoDigests 0}}' "$1"; }

images() {
  verify
  az acr login -n "$ACR" --subscription "$SUB" >/dev/null
  tag=$(git rev-parse --short=12 HEAD)$( [ -z "$(git status --porcelain)" ] || echo "-dirty-$(date +%s)")
  docker build -q -f gateways/litellm/open/Dockerfile --target door --build-arg "LITELLM_IMAGE=$LITELLM_IMAGE" \
    -t "$LOGIN/$NAME/door:$tag" . >/dev/null
  docker build -q -f gateways/litellm/runner/Dockerfile --build-arg AZURE=on --build-arg GATE=on --build-arg BASE=python:3.13-slim \
    --build-arg "SETTINGS_DIR=$SETTINGS_DIR" -t "$LOGIN/$NAME/runner:$tag" . >/dev/null
  for r in door runner; do docker push -q "$LOGIN/$NAME/$r:$tag" >/dev/null; done
  extra=""
  if [ "${DASHBOARD:-off}" = on ]; then
    mkdir -p .dashboard
    PYTHONPATH=src "$PY" -m onedoorai dashboard history --settings "$SETTINGS_DIR" --out .dashboard/history.json >&2 ||
      cp dashboard/no-history.json .dashboard/history.json
    docker build -q -f dashboard/Dockerfile --build-arg "SETTINGS_DIR=$SETTINGS_DIR" --build-arg HISTORY=.dashboard/history.json \
      -t "$LOGIN/$NAME/dashboard:$tag" . >/dev/null
    docker push -q "$LOGIN/$NAME/dashboard:$tag" >/dev/null
    docker pull -q --platform linux/amd64 "$SIGNIN_IMAGE" >/dev/null
    docker tag "$SIGNIN_IMAGE" "$LOGIN/$NAME/signin:v7.7.1"
    docker push -q "$LOGIN/$NAME/signin:v7.7.1" >/dev/null
    signin=$(az acr repository show -n "$ACR" --image "$NAME/signin:v7.7.1" --subscription "$SUB" --query digest -o tsv)
    extra=$(printf ', "dashboard": "%s", "signin": "%s"' "$(digest "$LOGIN/$NAME/dashboard:$tag")" "$LOGIN/$NAME/signin@$signin")
  fi
  printf '{"door": "%s", "runner": "%s"%s}\n' "$(digest "$LOGIN/$NAME/door:$tag")" "$(digest "$LOGIN/$NAME/runner:$tag")" "$extra" > "$IMAGES"
  say "\"step\": \"images\", \"tag\": \"$tag\""
}

# this machine's public address (the vaults' firewall lets it write the platform's secrets); DEPLOY_CIDR to name it
here() {
  [ -n "${DEPLOY_CIDR:-}" ] && { printf '%s' "$DEPLOY_CIDR"; return; }
  printf '%s/32' "$(curl -fsS --max-time 10 https://api.ipify.org)"
}

init() {
  $TF init -input=false -no-color -reconfigure -backend-config="storage_account_name=$STATE" \
    -backend-config="container_name=tfstate" -backend-config="key=platform.tfstate" -backend-config="use_azuread_auth=true" >/dev/null
  open_vaults
}

# Terraform reads the platform's secrets while it refreshes, before an apply could add this machine (deploy_cidr) to the
# vaults' firewall: a machine not already let in (a GitHub-hosted runner, a new laptop address) is added here first and
# taken out again when the run ends, so no runner's address stays (live test 2026-12-20). Nothing to do on the first
# deploy (no vaults yet: the apply lets deploy_cidr in) or with data_perimeter (the vaults take no public traffic).
OPENED=""
open_vaults() {
  [ -n "$OPENED" ] && return 0
  local ip v
  ip=$(here); ip=${ip%/32}
  # the vaults in the state (not the outputs: a destroy cut off halfway has removed those, live test 2026-12-20)
  for v in $($TF state pull 2>/dev/null | "$PY" -c 'import json,sys; print(" ".join(i["attributes"]["name"] for r in json.load(sys.stdin).get("resources", []) if r.get("type") == "azurerm_key_vault" and r.get("mode") == "managed" for i in r["instances"]))' 2>/dev/null | tr -d '\r'); do
    [ "$(az keyvault show -n "$v" --subscription "$SUB" --query properties.publicNetworkAccess -o tsv 2>/dev/null)" = Enabled ] || continue
    az keyvault show -n "$v" --subscription "$SUB" --query "properties.networkAcls.ipRules[].value" -o tsv |
      grep -qxE "$ip(/32)?" && continue # let in already (admin_cidrs, or the last apply from here)
    az keyvault network-rule add -n "$v" --ip-address "$ip/32" --subscription "$SUB" > /dev/null && OPENED="$OPENED $v"
  done
  [ -z "$OPENED" ] && return 0
  say "\"step\": \"vaults\", \"let in\": \"$ip\""
  trap close_vaults EXIT
  sleep 30 # the firewall takes a moment to apply the rule
}
close_vaults() {
  local ip v
  ip=$(here); ip=${ip%/32}
  for v in $OPENED; do az keyvault network-rule remove -n "$v" --ip-address "$ip/32" --subscription "$SUB" > /dev/null || true; done
  say "\"step\": \"vaults\", \"let out\": \"$ip\""
}

out() { $TF output -raw "$1" | tr -d '\r'; }

vars() {
  # no fresh build in this run: the images the platform runs now (its output), for a platform-only apply or a destroy
  [ -s "$IMAGES" ] || $TF output -json images > "$IMAGES" || { echo "no images: run deploy.sh images first" >&2; exit 1; }
  printf -- '-var=name=%s -var=region=%s -var=subscription_id=%s -var=registry=%s -var=state_account=%s -var=settings_dir=%s -var=images=%s -var=deploy_cidr=%s' \
    "$NAME" "$REGION" "$SUB" "$ACR" "$STATE" "../../../$SETTINGS_DIR" "$(tr -d '\n ' < "$IMAGES")" "$(here)"
  [ -n "${PLATFORM_TFVARS:-}" ] && printf ' -var-file=%s' "$PLATFORM_TFVARS"
  return 0
}

# restarts an app's running revision (new replicas read the newest secrets and keys) and waits for it to run again
restart() {
  local group=$1 app=$2 rev state
  rev=$(az containerapp show -g "$group" -n "$app" --subscription "$SUB" --query properties.latestRevisionName -o tsv)
  az containerapp revision restart -g "$group" -n "$app" --revision "$rev" --subscription "$SUB" >/dev/null
  for _ in $(seq 1 60); do
    sleep 10
    state=$(az containerapp revision show -g "$group" -n "$app" --revision "$rev" --subscription "$SUB" --query properties.runningState -o tsv)
    case "$state" in Running|RunningAtMaxScale) break ;; esac
  done
  say "\"step\": \"restart\", \"app\": \"$app\", \"state\": \"$state\""
}

# waits until an app's newest revision is the one that serves (after an apply changed it)
ready() {
  local group=$1 app=$2 latest ok
  for _ in $(seq 1 90); do
    latest=$(az containerapp show -g "$group" -n "$app" --subscription "$SUB" --query properties.latestRevisionName -o tsv)
    ok=$(az containerapp show -g "$group" -n "$app" --subscription "$SUB" --query properties.latestReadyRevisionName -o tsv)
    [ "$latest" = "$ok" ] && { say "\"step\": \"ready\", \"app\": \"$app\", \"revision\": \"$ok\""; return 0; }
    sleep 10
  done
  echo "$app: revision $latest is not ready after 15 minutes" >&2
  return 1
}

# the OIDC client's secret, straight into the platform's vault (after the apply has made its placeholder)
client_secret() {
  [ -n "${DASHBOARD_CLIENT_SECRET:-}" ] || return 0
  local f w
  f=$(mktemp)
  printf '%s' "$DASHBOARD_CLIENT_SECRET" > "$f"
  # a file, not --value, so the secret is never on a command line; az on Windows needs the file's Windows path
  w=$f
  command -v cygpath >/dev/null 2>&1 && w=$(cygpath -w "$f")
  az keyvault secret set --vault-name "$(out platform_vault)" -n dashboard-client-secret --file "$w" --encoding utf-8 \
    --subscription "$SUB" >/dev/null || { rm -f "$f"; return 1; }
  rm -f "$f"
  restart "$(rg1)" "$NAME-signin"
  say "\"step\": \"dashboard client secret\""
}

rg1() { $TF output -json resource_groups | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["region1"])' | tr -d '\r'; }

platform() {
  not_failed_over
  init
  # shellcheck disable=SC2046
  $TF apply -input=false -no-color -auto-approve $(vars)
  say "\"step\": \"platform\""
  client_secret
}

tasks() {
  not_failed_over
  init
  local g
  g=$(rg1)
  job "$g" "$NAME-migrate"
  job "$g" "$NAME-runner" MODE=dbinit
  job "$g" "$NAME-runner" MODE=apply
  # the door, and the developers' door when there is one (both read the keys the apply just made)
  restart "$g" "$NAME-door"
  az containerapp show -g "$g" -n "$NAME-developer" --subscription "$SUB" >/dev/null 2>&1 && restart "$g" "$NAME-developer"
  roll_second
}

# the second region's door, when there is one: "<resource group>"
second_group() {
  # empty (no output yet) or null (no second region): nothing
  $TF output -json second_region 2>/dev/null | "$PY" -c 'import json,sys; t=sys.stdin.read().strip(); v=json.loads(t) if t else None; print(v["resource"]) if v else None' | tr -d '\r'
}

roll_second() {
  local g
  g=$(second_group || true)
  [ -n "$g" ] || return 0
  restart "$g" "$NAME-door"
}

destroy() {
  init
  # The records' account (the evidence and audit containers, whose blobs are kept for evidence_retention_days) leaves
  # the state first, so the destroy does not fail on blobs still under their retention. It stays as it is until the
  # retention ends; then delete it by hand (README, Tear down).
  local kept
  # the records account only (records["records"] and its containers): the words account, which holds real questions
  # and answers, goes with the platform (live test 2026-12-20: it was kept too)
  kept=$($TF state list 2>/dev/null | grep -E '^azurerm_storage_(account\.records\["records"\]|container\.records\[|container_immutability_policy\.records\[)' || true)
  if [ -n "$kept" ]; then
    # shellcheck disable=SC2086
    $TF state rm $kept >/dev/null
    say "\"step\": \"records\", \"kept\": \"$(echo "$kept" | tr '\n' ' ' | tr -d '"')\""
  fi
  # The apps' custom addresses go with their apps: deleting one on its own makes Container Apps provision a new revision
  # of the app, which never becomes ready once the destroy has taken what it needs (live test 2026-12-20: 20 minutes,
  # then "Operation expired"). They leave the state, and the apps' deletion removes them. The environments' certificates
  # leave it too: Terraform would delete them alongside the apps that still use them (CertificateInUse, live test
  # 2026-12-21); each environment's deletion, after its apps, removes its certificate. The vaults' secrets leave it as
  # well: with data_perimeter the vaults take no traffic from outside the network, so Terraform could not read them to
  # refresh (ForbiddenByConnection, live test 2026-12-21); each vault's deletion removes its secrets.
  local domains
  domains=$($TF state list 2>/dev/null | grep -E '^(module\.[^ ]+\.)?azurerm_(container_app_(custom_domain|environment_certificate)|key_vault_secret)\.' || true)
  # shellcheck disable=SC2086
  [ -z "$domains" ] || $TF state rm $domains >/dev/null
  # shellcheck disable=SC2046
  $TF destroy -input=false -no-color -auto-approve $(vars)
  say "\"step\": \"destroy\""
}

# refuses while the database's copy is promoted (db_failover.sh writes the mark, db_failback.sh removes it)
not_failed_over() {
  if [ "$(az storage blob exists --account-name "$STATE" -c tfstate -n failover/promoted --auth-mode login \
    --subscription "$SUB" --query exists -o tsv 2>/dev/null)" = true ]; then
    echo "the database's copy is promoted (scripts/db_failover.sh): run scripts/db_failback.sh first" >&2
    exit 1
  fi
}

# The upgrade lane, as on the other clouds: the runner image and canary_door are new, the first region's door keeps the
# image it runs now; the migration, the admin service and the second region's door take the new one; the probe and the
# settings run; then the first region's door moves too.
upgrade() {
  not_failed_over
  init
  [ -n "$(second_group)" ] || { echo "the upgrade lane needs second_region (a door to try the new image on first)" >&2; exit 1; }
  local now new lane g
  now=$($TF output -json images)
  images
  new=$(tr -d '\n' < "$IMAGES")
  lane=$("$PY" -c 'import json,sys; n=json.loads(sys.argv[1]); o=json.loads(sys.argv[2]); n["door"]=o["door"]; print(json.dumps(n))' "$new" "$now")
  printf '%s\n' "$lane" > "$IMAGES"
  # shellcheck disable=SC2046
  $TF apply -input=false -no-color -auto-approve $(vars) \
    "-var=canary_door=$("$PY" -c 'import json,sys; print(json.loads(sys.argv[1])["door"])' "$new")"
  say "\"step\": \"lane\", \"first region\": \"kept\""
  g=$(rg1)
  job "$g" "$NAME-migrate"
  ready "$g" "$NAME-admin"
  ready "$(second_group)" "$NAME-door"
  job "$g" "$NAME-runner" MODE=probe
  job "$g" "$NAME-runner" MODE=apply
  say "\"step\": \"lane\", \"second region\": \"passed\""
  printf '%s\n' "$new" > "$IMAGES"
  platform
  ready "$g" "$NAME-door"
  tasks
}

plan() {
  not_failed_over
  init
  # shellcheck disable=SC2046
  $TF plan -input=false -no-color $(vars)
}

case "$WHAT" in
  plan) plan ;;
  images) images ;;
  platform) platform ;;
  tasks) tasks ;;
  all) images; platform; tasks ;; # one after another, not a && chain: bash ignores set -e inside a function called in one
  destroy) destroy ;;
  upgrade) upgrade ;;
  *) echo "usage: deploy.sh plan|images|platform|tasks|all|upgrade|destroy" >&2; exit 2 ;;
esac
