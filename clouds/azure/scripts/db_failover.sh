#!/usr/bin/env bash
# Makes the database's copy in the second region the database: promotes it, points db.<domain> at it, and restarts the
# doors in both regions so every connection is new. Writes not yet copied can be lost (the copy is asynchronous): a few
# seconds of spend; in a drill with the first database still up, its writes during the promotion too (see the README).
# Afterwards deploy.sh refuses plan, platform and tasks until db_failback.sh has run.
#   terraform -chdir=clouds/azure/platform output -json db_failover | clouds/azure/scripts/db_failover.sh
# Keep that output somewhere before you need it: when the first region is down, the state account may be slow to answer.
set -euo pipefail
in="$(cat)"
# shellcheck source=SCRIPTDIR/db_common.sh
. "$(dirname "$0")/db_common.sh"
[ "$(get replica)" != null ] || { echo "no database copy: second_region.db_replica is off" >&2; exit 1; }
# the mark first (deploy.sh refuses while it is there); its text goes in as data: no temporary file (az on Windows
# cannot see Git Bash's /tmp)
mark upload --data "promoted $(date -u +%Y-%m-%dT%H:%M:%SZ)" --overwrite > /dev/null ||
  echo "could not write the failover mark in $state (is region 1 down?): do not deploy until db_failback.sh has run" >&2
if promoted; then
  # a run before was cut off after the promotion: point the name and restart the doors only
  echo "$(get replica) is already promoted: pointing db.<domain> at it and restarting the doors" >&2
else
  echo "promoting $(get replica) in $group2" >&2
  # forced: no wait for the first database (it may be down); planned (switchover) would need it to answer
  az postgres flexible-server replica promote -g "$group2" -n "$(get replica)" --promote-mode standalone --promote-option forced \
    --subscription "$SUB" --yes > /dev/null
  for i in $(seq 1 90); do # up to 15 minutes
    promoted && [ "$(az postgres flexible-server show -g "$group2" -n "$(get replica)" --subscription "$SUB" \
      --query state -o tsv)" = Ready ] && break
    [ "$i" = 90 ] && { echo "the promotion did not finish in 15 minutes: run this script again to finish" >&2; exit 1; }
    sleep 10
  done
fi
point_db "$(get replica_fqdn)"
restart_doors
echo "done: check that the doors are ready, then run the checks as each team" >&2
