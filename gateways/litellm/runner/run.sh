#!/bin/sh
# MODE=plan (the default): fails when LiteLLM differs from the settings. MODE=apply: makes it match.
set -u
fail() {
  echo "{\"severity\":\"ERROR\",\"message\":\"config run failed\",\"mode\":\"${MODE:-plan}\",\"why\":\"$1\"}"
  exit 1
}
# the eval gate's own line (since 1.1.4): a gate run that does not pass is not a settings failure, so it never says
# "config run failed". outcome: failed (a score below its threshold: a result, in the summary and the bot PR) or error
# (no verdict: the gate's own alert)
gate_fail() {
  echo "{\"severity\":\"ERROR\",\"message\":\"eval gate run failed\",\"mode\":\"gate\",\"outcome\":\"$1\",\"why\":\"$2\"}"
  exit 1
}
if [ "${MODE:-plan}" = gate ]; then
  # the eval gate (eval_gate): no admin service and no Terraform; the eval keys are read from the key store (GATE_KEYS:
  # Secret Manager on Google Cloud, aws-secrets-manager on AWS) by this job's own identity. PYTHONPATH is emptied so the installed package is used: Inspect names the plug-in's hook after it.
  PYTHONPATH= python -c "import inspect_ai, onedoorai.gate" 2>/dev/null || gate_fail error "this runner image has no eval gate (build it with GATE=on)"
  if [ -n "${LLM_CA_PEM:-}" ]; then # a private certificate authority for the door
    cat /etc/ssl/certs/ca-certificates.crt > /tmp/ca.pem && printf '%s\n' "$LLM_CA_PEM" >> /tmp/ca.pem && export SSL_CERT_FILE=/tmp/ca.pem
  fi
  PYTHONPATH= python -m onedoorai gate --settings "${GATE_SETTINGS:-/repo/settings/current}" --keys "${GATE_KEYS:-secret-manager}"
  code=$?
  [ "$code" = 0 ] && exit 0
  [ "$code" = 1 ] && gate_fail failed "the eval gate: failed, a score is below its threshold"
  gate_fail error "the eval gate: an error, an incomplete or cancelled run, or evidence not stored (see the llm eval gate lines)"
fi
if [ "${MODE:-plan}" = jwks ]; then
  # 1.1.6 (D12): its own job (<name>-jwks) with Cloud Run's default egress and no VPC: publishes the allow-listed
  # issuers' keys to Secret Manager for the gateway, which has no internet route. No admin service, no Terraform.
  python -m onedoorai jwks || fail "the issuers' keys were not published (see the jwks lines)"
  exit 0
fi
if [ "${MODE:-plan}" = pricecheck ]; then
  # the usage records against the bill: no admin service and no Terraform (on AWS it runs in the egress subnets, whose
  # security group the admin service does not accept: found live)
  if [ "${TF_VAR_cloud:-}" = aws ] || [ "${TF_VAR_cloud:-}" = azure ]; then python -m onedoorai pricecheck --cloud "$TF_VAR_cloud" || fail "the price check"
  else python -m onedoorai pricecheck --usage "$USAGE_DATASET" --billing "$BILLING_EXPORT" || fail "the price check"; fi
  exit 0
fi
if [ "${MODE:-plan}" = dbcopy ]; then
  # the AWS and Azure editions' failback (clouds/<cloud>/scripts/db_failback.sh): both databases (LiteLLM's and the usage records')
  # from the promoted copy (DBCOPY_FROM, its address) into the first region's database (DBCOPY_TO), with the same user
  # and password; what is in the target is replaced. No admin service, no Terraform.
  [ -n "${DBCOPY_FROM:-}" ] && [ -n "${DBCOPY_TO:-}" ] || fail "DBCOPY_FROM and DBCOPY_TO are needed"
  base="${DATABASE_URL%/*}"
  for db in litellm usage; do
    from="$(printf '%s' "$base" | sed "s#@[^:/]*#@${DBCOPY_FROM}#")/$db?sslmode=require"
    to="$(printf '%s' "$base" | sed "s#@[^:/]*#@${DBCOPY_TO}#")/$db?sslmode=require"
    # to a file first (sh has no pipefail: a failed dump must not pass for an empty one); pg_dump 17 writes
    # SET transaction_timeout, which a PostgreSQL 16 server refuses (found live): that one line is dropped
    pg_dump --clean --if-exists --no-owner -f "/tmp/$db.sql" "$from" || fail "the dump of $db"
    sed '/^SET transaction_timeout = /d' "/tmp/$db.sql" | psql -v ON_ERROR_STOP=1 -q "$to" > /dev/null || fail "the copy of $db"
    rm -f "/tmp/$db.sql"
    echo "{\"severity\":\"INFO\",\"message\":\"database copied\",\"database\":\"$db\"}"
  done
  exit 0
fi
if [ "${MODE:-plan}" = dbinit ]; then
  # the AWS and Azure editions: the usage records' database (RDS; Azure Database for PostgreSQL) with its table and the
  # writer and reader roles, from inside the network; safe to run again. No admin service, no Terraform.
  python -m onedoorai.adapters.cost_sink.postgres init || fail "the usage database was not made (see the usage database line)"
  exit 0
fi
cat > /tmp/terraformrc <<EOF
provider_installation {
  filesystem_mirror { path = "/providers" }
}
EOF
export TF_CLI_CONFIG_FILE=/tmp/terraformrc
python -m onedoorai admin &
for i in $(seq 1 60); do
  python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:9000/health/liveliness', timeout=5)" 2>/dev/null && break
  [ "$i" = 60 ] && fail "the admin service did not answer"
  sleep 3
done
if [ "${STATE_BACKEND:-gcs}" = azurerm ]; then
  # the Azure edition: the state in a Blob container, locked with a blob lease, read and written with this job's
  # managed identity. Terraform asks a managed identity only the VM way, so a local endpoint answers it that way with
  # this job's token (onedoorai.adapters._azure token-server, loopback only); no key or secret in the configuration.
  python -m onedoorai.adapters._azure token-server 9001 > /tmp/tokens.log 2>&1 &
  for i in $(seq 1 20); do
    python -c "import socket; socket.create_connection(('127.0.0.1', 9001), 2)" 2>/dev/null && break
    [ "$i" = 20 ] && { cat /tmp/tokens.log; fail "the local token endpoint did not start"; }
    sleep 1
  done
  printf 'terraform {\n  backend "azurerm" {}\n}\n' > backend_override.tf
  terraform init -input=false -no-color -backend-config="storage_account_name=${STATE_ACCOUNT}" \
    -backend-config="container_name=${STATE_CONTAINER:-tfstate}" -backend-config="key=config.tfstate" \
    -backend-config="use_azuread_auth=true" -backend-config="use_msi=true" -backend-config="msi_endpoint=http://127.0.0.1:9001/token" \
    -backend-config="client_id=${AZURE_CLIENT_ID}" -backend-config="tenant_id=${AZURE_TENANT_ID}" \
    -backend-config="subscription_id=${AZURE_SUBSCRIPTION_ID}" > /tmp/init.log 2>&1 \
    || { cat /tmp/init.log; fail "terraform init"; }
elif [ "${STATE_BACKEND:-gcs}" = s3 ]; then
  # the AWS edition: the state in S3, locked with S3's own lock file (no DynamoDB); the module's backend "gcs" is
  # replaced by this override, written into the working copy for this run only
  printf 'terraform {\n  backend "s3" {}\n}\n' > backend_override.tf
  terraform init -input=false -no-color -backend-config="bucket=${STATE_BUCKET}" -backend-config="key=config/terraform.tfstate" \
    -backend-config="region=${AWS_REGION}" -backend-config="use_lockfile=true" -backend-config="encrypt=true" > /tmp/init.log 2>&1 \
    || { cat /tmp/init.log; fail "terraform init"; }
else
  terraform init -input=false -no-color -backend-config="bucket=${STATE_BUCKET}" -backend-config="prefix=config" > /tmp/init.log 2>&1 \
    || { cat /tmp/init.log; fail "terraform init"; }
fi
keys() {
  terraform output -json keys > /tmp/wanted.json || fail "terraform output"
  python -m onedoorai keys --wanted /tmp/wanted.json "$@"
}
case "${MODE:-plan}" in
  apply)
    # once more after a pause: a new admin instance can lose its database for a moment (503 no_db_connection, seen in QA)
    terraform apply -input=false -no-color -auto-approve       || { echo '{"message": "config apply failed, trying once more in 30 s", "severity": "WARNING"}'; sleep 30
           terraform apply -input=false -no-color -auto-approve; } || fail "terraform apply"
    keys --apply || fail "the key step"
    ;;
  audit) python -m onedoorai audit || fail "the admin record" ;;
  budgets) python -m onedoorai budgets || fail "the budget levels" ;;
  probe) keys --probe || fail "the upgrade is refused: this LiteLLM no longer accepts the keys' way of making values" ;;
  destroy) terraform destroy -input=false -no-color -auto-approve || fail "terraform destroy" ;;
  plan)
    terraform plan -input=false -no-color -detailed-exitcode
    code=$?
    [ "$code" = 2 ] && fail "LiteLLM differs from the settings"
    [ "$code" = 0 ] || fail "terraform plan"
    keys
    code=$?
    [ "$code" = 2 ] && fail "the keys differ from the settings"
    [ "$code" = 0 ] || fail "the key step"
    ;;
  *) fail "MODE is plan, apply, audit, budgets, pricecheck, probe, gate, jwks, dbinit, dbcopy or destroy" ;;
esac
