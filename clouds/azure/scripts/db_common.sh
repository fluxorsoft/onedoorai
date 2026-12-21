# shellcheck shell=bash disable=SC2034,SC2154
# Shared by db_failover.sh and db_failback.sh: reads the platform's db_failover output (on stdin), points db.<domain>,
# restarts the doors. Every az call names the subscription (AZURE_SUBSCRIPTION_ID).
SUB=${AZURE_SUBSCRIPTION_ID:?AZURE_SUBSCRIPTION_ID: the subscription to use (every az call names it)}
# az and Python on Windows end their lines with CR (stripped here), and Git Bash rewrites /subscriptions/... arguments
# as Windows paths (MSYS_NO_PATHCONV): both off, so every value is the same as on Linux
az() { MSYS_NO_PATHCONV=1 command az "$@" | tr -d '\r'; }
py="$(command -v python3 || command -v python || true)"
get() { "$py" -c "import json,sys; v=json.load(sys.stdin).get(sys.argv[1]); print('null' if v is None else v)" "$1" <<< "$in" | tr -d '\r'; }
list() { "$py" -c "import json,sys; print('\n'.join(json.load(sys.stdin)[sys.argv[1]]))" "$1" <<< "$in" | tr -d '\r'; }
[ "$(get name)" != null ] || { echo "no db_failover output: the platform has no second_region" >&2; exit 1; }
name="$(get name)" group="$(get group)" group2="$(get group2)" state="$(get state_account)"
marker="failover/promoted"

# the name the private zone gives db.<domain>
point_db() {
  local host=$1
  echo "pointing db.<domain> at $host" >&2
  az rest --method patch --uri "https://management.azure.com$(get record)?api-version=2024-06-01" --subscription "$SUB" \
    --body "{\"properties\": {\"ttl\": 60, \"cnameRecord\": {\"cname\": \"$host\"}}}" > /dev/null
}

# new door replicas everywhere, so every connection is new. A region that does not answer is said and skipped.
restart_doors() {
  local a g rev
  for g in "$group" "$group2"; do
    for a in $(list apps); do
      [ "$g" = "$group2" ] && [ "$a" != "$name-door" ] && continue # region 2 has the door only
      rev=$(az containerapp show -g "$g" -n "$a" --subscription "$SUB" --query properties.latestRevisionName -o tsv 2>/dev/null) || {
        echo "  $g did not answer: restart $a there when it is back" >&2; continue; }
      echo "restarting $a in $g" >&2
      az containerapp revision restart -g "$g" -n "$a" --revision "$rev" --subscription "$SUB" > /dev/null ||
        echo "  $g did not answer: restart $a there when it is back" >&2
    done
  done
}

# the replica's role: Replica (or AsyncReplica, GeoAsyncReplica) while it copies; once promoted, None or Primary
# (Azure answered Primary in the live test of 2026-12-20; older answers were None)
role_of() { az postgres flexible-server show -g "$group2" -n "$(get replica)" --subscription "$SUB" --query replicationRole -o tsv; }
promoted() { case "$(role_of)" in None | Primary) return 0 ;; *) return 1 ;; esac; }
mark() { az storage blob "$@" --account-name "$state" -c tfstate -n "$marker" --auth-mode login --subscription "$SUB"; }
