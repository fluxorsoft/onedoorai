#!/usr/bin/env bash
# The eval gate on AWS, for .github/workflows/gate.yml (cloud: aws): what gcloud does there on Google Cloud. Runs with
# the GitHub deploy role (OIDC, no stored keys); NAME and REGION as in deploy.sh.
#
#   gate.sh run              the runner task with MODE=gate inside the VPC (the door's subnets, the runner's security
#                            group); GATE_ALIASES, GATE_TASKS, GATE_RUN_ID, GATE_COMMIT from ALIASES, TASKS, RUN_ID,
#                            COMMIT. Prints the gate's lines and exits with the runner's code (0 passed, 1 failed, 2 other)
#   gate.sh list <regex>     the evidence bucket's objects whose key matches, as s3:// addresses
#   gate.sh cp <s3 uri> <file>
set -euo pipefail
NAME=${NAME:-onedoorai}
REGION=${REGION:-eu-north-1}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="$NAME-evidence-$ACCOUNT"

run() {
  local net sg overrides arn status code
  net=$(aws ecs describe-services --region "$REGION" --cluster "$NAME" --services "$NAME-door" \
    --query 'services[0].networkConfiguration.awsvpcConfiguration.subnets' --output text | tr '\t' ',')
  sg=$(aws ec2 describe-security-groups --region "$REGION" --filters "Name=group-name,Values=$NAME-runner" \
    --query 'SecurityGroups[0].GroupId' --output text)
  overrides=$(jq -cn --arg a "${ALIASES:-}" --arg t "${TASKS:-}" --arg r "${RUN_ID:-}" --arg c "${COMMIT:-}" \
    '{containerOverrides: [{name: "runner", environment: [{name: "MODE", value: "gate"}, {name: "GATE_ALIASES", value: $a},
      {name: "GATE_TASKS", value: $t}, {name: "GATE_RUN_ID", value: $r}, {name: "GATE_COMMIT", value: $c}]}]}')
  arn=$(aws ecs run-task --region "$REGION" --cluster "$NAME" --task-definition "$NAME-runner" --launch-type FARGATE \
    --network-configuration "awsvpcConfiguration={subnets=[$net],securityGroups=[$sg],assignPublicIp=DISABLED}" \
    --overrides "$overrides" --query 'tasks[0].taskArn' --output text)
  # a gate can run for an hour; the CLI's waiter stops after ten minutes
  for _ in $(seq 1 240); do
    status=$(aws ecs describe-tasks --region "$REGION" --cluster "$NAME" --tasks "$arn" --query 'tasks[0].lastStatus' --output text)
    [ "$status" = STOPPED ] && break
    sleep 20
  done
  code=$(aws ecs describe-tasks --region "$REGION" --cluster "$NAME" --tasks "$arn" --query 'tasks[0].containers[0].exitCode' --output text)
  aws logs get-log-events --region "$REGION" --log-group-name "/$NAME/runner" --log-stream-name "runner/runner/${arn##*/}" \
    --query 'events[].message' --output text 2>/dev/null | tr '\t' '\n' | grep -F '"llm eval gate"' || true
  [ "$code" = None ] && code=2 # stopped without an exit code (for example it never started)
  exit "$code"
}

case "${1:-}" in
  run) run ;;
  list) aws s3 ls --region "$REGION" "s3://$BUCKET/evidence/" --recursive | awk '{print $4}' | grep -E "$2" | sed "s#^#s3://$BUCKET/#" || true ;;
  cp) aws s3 cp --region "$REGION" --only-show-errors "$2" "$3" ;;
  *) echo "usage: gate.sh run | list <regex> | cp <s3 uri> <file>" >&2; exit 2 ;;
esac
