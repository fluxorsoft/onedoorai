#!/usr/bin/env bash
# The eval gate on Azure, for .github/workflows/gate.yml (cloud: azure): what gcloud does there on Google Cloud. Runs
# with the GitHub deploy identity (OIDC, no stored secrets); NAME and AZURE_SUBSCRIPTION_ID as in deploy.sh.
#
#   gate.sh run              the runner job with MODE=gate inside the network; GATE_ALIASES, GATE_TASKS, GATE_RUN_ID,
#                            GATE_COMMIT from ALIASES, TASKS, RUN_ID, COMMIT. Prints the gate's lines and exits 0 when
#                            it passed, 1 when it failed, 2 otherwise
#   gate.sh list <regex>     the evidence container's blobs whose name matches, as azblob://<account>/<blob> addresses
#                            (the blob's name starts with evidence/, as the S3 keys do on AWS)
#   gate.sh cp <azblob uri> <file>
set -euo pipefail
NAME=${NAME:-onedoorai}
SUB=${AZURE_SUBSCRIPTION_ID:?AZURE_SUBSCRIPTION_ID: the subscription to use (every az call names it)}
GROUP=${GROUP:-$NAME-region1}
# az and Python on Windows end their lines with CR (stripped here), and Git Bash rewrites /subscriptions/... arguments
# as Windows paths (MSYS_NO_PATHCONV): both off, so every value is the same as on Linux
az() { MSYS_NO_PATHCONV=1 command az "$@" | tr -d '\r'; }
PY=$(command -v python3 || command -v python)
# the records' account: <name>rec<suffix>, the only one in the shared group with the evidence container
account() {
  az storage account list -g "${SHARED_GROUP:-$NAME-shared}" --subscription "$SUB" --query "[?starts_with(name, '${NAME}rec')].name | [0]" -o tsv
}

run() {
  local out code=0
  out=$(mktemp)
  LOG_WORKSPACE=$(az monitor log-analytics workspace show -g "$GROUP" -n "$NAME-logs" --subscription "$SUB" --query customerId -o tsv) \
    "$PY" "$(dirname "$0")/job.py" "$GROUP" "$NAME-runner" MODE=gate "GATE_ALIASES=${ALIASES:-}" "GATE_TASKS=${TASKS:-}" \
    "GATE_RUN_ID=${RUN_ID:-}" "GATE_COMMIT=${COMMIT:-}" --grep '"llm eval gate"' --wait 70 > "$out" || code=$?
  grep -v '^{"message": "job"' "$out" || true
  rm -f "$out"
  exit "$code"
}

case "${1:-}" in
  run) run ;;
  list)
    a=$(account)
    az storage blob list --account-name "$a" -c evidence --prefix evidence/ --auth-mode login --subscription "$SUB" \
      --num-results '*' --query '[].name' -o tsv | grep -E "$2" | sed "s#^#azblob://$a/#" || true ;;
  cp)
    rest=${2#azblob://}; a=${rest%%/*}; path=${rest#*/}
    az storage blob download --account-name "$a" -c evidence -n "$path" -f "$3" --auth-mode login --subscription "$SUB" --only-show-errors > /dev/null ;;
  *) echo "usage: gate.sh run | list <regex> | cp <azblob uri> <file>" >&2; exit 2 ;;
esac
