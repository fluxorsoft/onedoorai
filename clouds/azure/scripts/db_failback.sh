#!/usr/bin/env bash
# After db_failover.sh, when the first region is well again: copies both databases from the promoted copy back into the
# first region's database (the runner's MODE=dbcopy, inside the network), points db.<domain> at it, restarts the doors,
# and deletes the promoted copy. The next deploy.sh platform makes a new copy. Writes between the copy and the restart
# are lost (~30 s of spend), and in a drill so are the first database's writes during the promotion (see the README).
#   terraform -chdir=clouds/azure/platform output -json db_failover | clouds/azure/scripts/db_failback.sh
set -euo pipefail
in="$(cat)"
# shellcheck source=SCRIPTDIR/db_common.sh
. "$(dirname "$0")/db_common.sh"
[ "$(role_of)" = None ] || { echo "$(get replica) is not promoted: nothing to fail back" >&2; exit 1; }
from="$(get replica_fqdn)" to="$(get primary_fqdn)"
echo "copying the databases from $from to $to" >&2
"$py" "$(dirname "$0")/job.py" "$group" "$name-runner" MODE=dbcopy "DBCOPY_FROM=$from" "DBCOPY_TO=$to" ||
  { echo "the copy failed (see the runner's log): db.<domain> still points at the copy" >&2; exit 1; }
point_db "$to"
restart_doors
echo "deleting the promoted copy $(get replica)" >&2
az postgres flexible-server delete -g "$group2" -n "$(get replica)" --subscription "$SUB" --yes > /dev/null
mark delete > /dev/null
echo "done: run the checks as each team, then deploy.sh platform (it makes a new copy)" >&2
