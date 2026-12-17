#!/usr/bin/env bash
# After db_failover.sh, when the first region is well again: copies both databases from the promoted copy back into the
# first region's database (the runner's MODE=dbcopy, inside the VPC), points db.<domain> at it, restarts the doors, and
# deletes the promoted copy. The next deploy.sh platform makes a new copy. Writes between the copy and the restart are
# lost (~30 s of spend), and in a drill so are the first database's writes during the promotion (see the README).
#   terraform -chdir=clouds/aws/platform output -json db_failover | clouds/aws/scripts/db_failback.sh
set -euo pipefail
in="$(cat)"
# shellcheck source=SCRIPTDIR/db_common.sh
. "$(dirname "$0")/db_common.sh"
[ "$(source_of)" = None ] || { echo "$(get replica) is not promoted: nothing to fail back" >&2; exit 1; }
from="$(address "$region2" "$(get replica)")" to="$(address "$region" "$(get primary)")"
echo "copying the databases from $from to $to" >&2
subnets="$(list subnets | paste -sd, -)"
arn=$(aws ecs run-task --region "$region" --cluster "$(get cluster)" --task-definition "$(get runner_task)" --launch-type FARGATE \
  --network-configuration "awsvpcConfiguration={subnets=[$subnets],securityGroups=[$(get runner_group)],assignPublicIp=DISABLED}" \
  --overrides "$(printf '{"containerOverrides":[{"name":"runner","environment":[{"name":"MODE","value":"dbcopy"},{"name":"DBCOPY_FROM","value":"%s"},{"name":"DBCOPY_TO","value":"%s"}]}]}' "$from" "$to")" \
  --query 'tasks[0].taskArn' --output text)
aws ecs wait tasks-stopped --region "$region" --cluster "$(get cluster)" --tasks "$arn"
code=$(aws ecs describe-tasks --region "$region" --cluster "$(get cluster)" --tasks "$arn" --query 'tasks[0].containers[0].exitCode' --output text)
[ "$code" = 0 ] || { echo "the copy failed (exit $code; see /$name/runner): db.<domain> still points at the copy" >&2; exit 1; }
point_db "$to"
restart_doors
echo "deleting the promoted copy $(get replica)" >&2
aws rds modify-db-instance --region "$region2" --db-instance-identifier "$(get replica)" --no-deletion-protection --apply-immediately > /dev/null
aws rds delete-db-instance --region "$region2" --db-instance-identifier "$(get replica)" --skip-final-snapshot > /dev/null
aws rds wait db-instance-deleted --region "$region2" --db-instance-identifier "$(get replica)"
aws s3 rm "s3://$bucket/$marker" --region "$region" > /dev/null
echo "done: run the checks as each team, then deploy.sh platform (it makes a new copy)" >&2
