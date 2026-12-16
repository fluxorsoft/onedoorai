# shellcheck shell=bash disable=SC2034,SC2154
# Shared by db_failover.sh and db_failback.sh: reads the platform's db_failover output (on stdin), restarts the doors.
py="$(command -v python3 || command -v python || true)"
get() { # jq if present, else Python
  if command -v jq > /dev/null; then jq -r ".$1 // \"null\"" <<< "$in"; else "$py" -c "import json,sys; v=json.load(sys.stdin).get(sys.argv[1]); print('null' if v is None else v)" "$1" <<< "$in"; fi | tr -d '\r'
}
list() {
  if command -v jq > /dev/null; then jq -r ".$1[]" <<< "$in"; else "$py" -c "import json,sys; print('\n'.join(json.load(sys.stdin)[sys.argv[1]]))" "$1" <<< "$in"; fi | tr -d '\r'
}
[ "$(get name)" != null ] || { echo "no db_failover output: the platform has no second_region" >&2; exit 1; }
name="$(get name)" region="$(get region)" region2="$(get second_region)" bucket="$(get state_bucket)"
marker="failover/promoted"

# the address the private zone gives db.<domain>
point_db() {
  local address=$1
  echo "pointing $(get record) at $address" >&2
  aws route53 change-resource-record-sets --hosted-zone-id "$(get zone)" --change-batch "$(printf \
    '{"Changes":[{"Action":"UPSERT","ResourceRecordSet":{"Name":"%s","Type":"CNAME","TTL":30,"ResourceRecords":[{"Value":"%s"}]}}]}' \
    "$(get record)" "$address")" > /dev/null
}

# new door tasks everywhere, so every connection is new. A region that is down is said and skipped.
restart_doors() {
  local s
  for s in $(list services); do
    echo "restarting $s in $region" >&2
    aws ecs update-service --region "$region" --cluster "$(get cluster)" --service "$s" --force-new-deployment > /dev/null ||
      echo "  $region did not answer: restart $s there when it is back" >&2
  done
  for s in $(list services2); do
    echo "restarting $s in $region2" >&2
    aws ecs update-service --region "$region2" --cluster "$(get cluster2)" --service "$s" --force-new-deployment > /dev/null ||
      echo "  $region2 did not answer: restart $s there when it is back" >&2
  done
}

address() { aws rds describe-db-instances --region "$1" --db-instance-identifier "$2" --query 'DBInstances[0].Endpoint.Address' --output text; }
source_of() { aws rds describe-db-instances --region "$region2" --db-instance-identifier "$(get replica)" --query 'DBInstances[0].ReadReplicaSourceDBInstanceIdentifier' --output text; }
