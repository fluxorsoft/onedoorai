#!/usr/bin/env bash
# Makes the database's copy in the second region the database: promotes it, points db.<domain> at it, and restarts the
# doors in both regions so every connection is new. Writes not yet copied can be lost (the copy is asynchronous): a few
# seconds of spend; in a drill with the first database still up, its writes during the promotion too (see the README).
# Afterwards deploy.sh refuses plan, platform and tasks until db_failback.sh has run.
#   terraform -chdir=clouds/aws/platform output -json db_failover | clouds/aws/scripts/db_failover.sh
# Keep that output somewhere before you need it: when the first region is down, the state bucket may be too.
set -euo pipefail
in="$(cat)"
# shellcheck source=SCRIPTDIR/db_common.sh
. "$(dirname "$0")/db_common.sh"
[ "$(get replica)" != null ] || { echo "no database copy: second_region.db_replica is off" >&2; exit 1; }
[ "$(source_of)" != None ] || { echo "$(get replica) is already promoted: run db_failback.sh when the first region is well" >&2; exit 1; }
printf 'promoted %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" | aws s3 cp - "s3://$bucket/$marker" --region "$region" > /dev/null ||
  echo "could not write the failover mark in s3://$bucket (is $region down?): do not deploy until db_failback.sh has run" >&2
echo "promoting $(get replica) in $region2" >&2
aws rds promote-read-replica --region "$region2" --db-instance-identifier "$(get replica)" > /dev/null
for i in $(seq 1 90); do # up to 15 minutes: a promotion restarts the instance
  sleep 10
  [ "$(source_of)" = None ] && [ "$(aws rds describe-db-instances --region "$region2" --db-instance-identifier "$(get replica)" \
    --query 'DBInstances[0].DBInstanceStatus' --output text)" = available ] && break
  [ "$i" = 90 ] && { echo "the promotion did not finish in 15 minutes" >&2; exit 1; }
done
point_db "$(address "$region2" "$(get replica)")"
restart_doors
echo "done: check that the doors are ready, then run the checks as each team" >&2
