#!/usr/bin/env bash
# Deploys the AWS edition, in order: the images, the platform, LiteLLM's schema, the usage database, the settings and
# keys, then a new door. Run from the repository's root, with a role that may do all of it (the build role, or the
# GitHub deploy role through deploy-aws.yml).
#
#   AWS_PROFILE=<profile> NAME=onedoorai REGION=eu-north-1 SETTINGS_DIR=settings/aws-example \
#     PLATFORM_TFVARS=platform.tfvars clouds/aws/scripts/deploy.sh [images|platform|tasks|all|destroy]
#
#   images     build the door and runner images, push them to ECR, write their digests to /tmp/<name>-images.json;
#              with DASHBOARD=on also the dashboard (the settings and their Git history baked in) and the sign-in proxy
#              (oauth2-proxy, copied from its pinned digest into this account's ECR); with CAPTURE=on (a team keeps
#              its words) also the door's log router (gateways/litellm/aws/words)
#   plan       terraform plan of clouds/aws/platform with the images it runs now: what a deploy would change
#   platform   terraform apply of clouds/aws/platform (state in the bootstrap's bucket)
#   tasks      migrate, dbinit, then the runner's apply (the config step and the key step), then a new door
#   all        the three above
#   destroy    terraform destroy of the platform (the records' buckets are kept until their retention ends)
#   upgrade    the upgrade lane (needs second_region): new images; the migration, the admin service and the second
#              region's door take the new door image first (canary_door), the key probe and the settings run; only then
#              does the first region's door move. A failure stops the lane with the first region untouched.
#
# After scripts/db_failover.sh, plan, platform, tasks and upgrade refuse until scripts/db_failback.sh has run.
#
# The dashboard (platform variable dashboard): DASHBOARD=on, and DASHBOARD_CLIENT_SECRET (the OIDC client's secret) on
# the first deploy or to change it: deploy.sh puts it in Secrets Manager itself, so it is never in a plan or the state.
set -euo pipefail
NAME=${NAME:-onedoorai}
REGION=${REGION:-eu-north-1}
SETTINGS_DIR=${SETTINGS_DIR:-settings/example}
WHAT=${1:-all}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REGISTRY="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
STATE="${NAME}-state-${ACCOUNT}"
IMAGES=/tmp/${NAME}-images.json
LITELLM_IMAGE=$(tr -d '\r\n' < gateways/litellm/LITELLM_IMAGE)
# the open edition's sign-in proxy (local/compose.yaml): v7.7.1 by its multi-platform index digest
SIGNIN_IMAGE=quay.io/oauth2-proxy/oauth2-proxy:v7.7.1@sha256:f6a4aa83a27e316114bf79664302b1ffb2cc8ce697fb479273af4feb3fb16fe3
TF="${TERRAFORM:-terraform} -chdir=clouds/aws/platform" # TERRAFORM: another command (a container) where providers cannot run
COSIGN=${COSIGN:-cosign} # another command (a container) where cosign is not installed
say() { printf '{"message": "deploy", %s}\n' "$1"; }

# LiteLLM's image is built from only when its signature is BerriAI's release workflow's (as scripts/images.sh does for
# Google Cloud): on 21 October 2026 LiteLLM's latest and main-stable tags briefly carried malware.
verify() {
  $COSIGN verify "$LITELLM_IMAGE" \
    --certificate-identity="https://github.com/BerriAI/project-releaser/.github/workflows/release.yml@refs/heads/main" \
    --certificate-oidc-issuer="https://token.actions.githubusercontent.com" >/dev/null
  say "\"step\": \"signature\", \"verified\": true"
}

images() {
  verify
  aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY" >/dev/null
  tag=$(git rev-parse --short=12 HEAD)$( [ -z "$(git status --porcelain)" ] || echo "-dirty-$(date +%s)")
  docker build -q -f gateways/litellm/open/Dockerfile --target door --build-arg "LITELLM_IMAGE=$LITELLM_IMAGE" \
    -t "$REGISTRY/$NAME/door:$tag" . >/dev/null
  docker build -q -f gateways/litellm/runner/Dockerfile --build-arg AWS=on --build-arg GATE=on --build-arg BASE=python:3.13-slim \
    --build-arg "SETTINGS_DIR=$SETTINGS_DIR" -t "$REGISTRY/$NAME/runner:$tag" . >/dev/null
  for r in door runner; do docker push -q "$REGISTRY/$NAME/$r:$tag" >/dev/null; done
  door=$(docker inspect --format '{{index .RepoDigests 0}}' "$REGISTRY/$NAME/door:$tag")
  runner=$(docker inspect --format '{{index .RepoDigests 0}}' "$REGISTRY/$NAME/runner:$tag")
  extra=""
  if [ "${DASHBOARD:-off}" = on ]; then
    mkdir -p .dashboard
    PYTHONPATH=src python3 -m onedoorai dashboard history --settings "$SETTINGS_DIR" --out .dashboard/history.json >&2 ||
      cp dashboard/no-history.json .dashboard/history.json
    docker build -q -f dashboard/Dockerfile --build-arg "SETTINGS_DIR=$SETTINGS_DIR" --build-arg HISTORY=.dashboard/history.json \
      -t "$REGISTRY/$NAME/dashboard:$tag" . >/dev/null
    docker push -q "$REGISTRY/$NAME/dashboard:$tag" >/dev/null
    docker pull -q --platform linux/amd64 "$SIGNIN_IMAGE" >/dev/null
    docker tag "$SIGNIN_IMAGE" "$REGISTRY/$NAME/signin:v7.7.1"
    # the tag is immutable: an existing one is the same image (the digest above), so a refused push is fine
    docker push -q "$REGISTRY/$NAME/signin:v7.7.1" >/dev/null 2>&1 || true
    signin=$(aws ecr describe-images --region "$REGION" --repository-name "$NAME/signin" --image-ids imageTag=v7.7.1 \
      --query 'imageDetails[0].imageDigest' --output text)
    extra=$(printf ', "dashboard": "%s", "signin": "%s"' \
      "$(docker inspect --format '{{index .RepoDigests 0}}' "$REGISTRY/$NAME/dashboard:$tag")" "$REGISTRY/$NAME/signin@$signin")
  fi
  if [ "${CAPTURE:-off}" = on ]; then
    docker build -q --platform linux/amd64 -t "$REGISTRY/$NAME/words:$tag" gateways/litellm/aws/words >/dev/null
    docker push -q "$REGISTRY/$NAME/words:$tag" >/dev/null
    extra="$extra$(printf ', "words": "%s"' "$(docker inspect --format '{{index .RepoDigests 0}}' "$REGISTRY/$NAME/words:$tag")")"
  fi
  printf '{"door": "%s", "runner": "%s"%s}\n' "$door" "$runner" "$extra" > "$IMAGES"
  say "\"step\": \"images\", \"tag\": \"$tag\""
}

init() {
  $TF init -input=false -no-color -reconfigure -backend-config="bucket=$STATE" -backend-config="key=platform/terraform.tfstate" \
    -backend-config="region=$REGION" -backend-config="use_lockfile=true" -backend-config="encrypt=true" >/dev/null
}

vars() {
  # no fresh build in this run: the images the platform runs now (its output), for a platform-only apply or a destroy
  [ -s "$IMAGES" ] || $TF output -json images > "$IMAGES" || { echo "no images: run deploy.sh images first" >&2; exit 1; }
  printf -- '-var=name=%s -var=region=%s -var=state_bucket=%s -var=settings_dir=%s -var=images=%s' \
    "$NAME" "$REGION" "$STATE" "../../../$SETTINGS_DIR" "$(tr -d '\n ' < "$IMAGES")"
  [ -n "${PLATFORM_TFVARS:-}" ] && printf ' -var-file=%s' "$PLATFORM_TFVARS"
  return 0
}

# The records' buckets outlive a destroy (their objects are locked for evidence_retention_days). Those still there are
# named to the platform (existing_records), whose import blocks take them back into the state, so the apply puts their
# guards on again (not a "bucket already exists" error).
existing_records() {
  local k found=""
  for k in evidence audit; do
    aws s3api head-bucket --bucket "$NAME-$k-$ACCOUNT" >/dev/null 2>&1 && found="$found${found:+,}\"$k\""
  done
  printf '[%s]' "$found"
}

# the OIDC client's secret, straight into Secrets Manager (after the apply has made the secret): never in a plan or state
client_secret() {
  [ -n "${DASHBOARD_CLIENT_SECRET:-}" ] || return 0
  aws secretsmanager put-secret-value --region "$REGION" --secret-id "$NAME/platform/dashboard-client-secret" \
    --secret-string "$DASHBOARD_CLIENT_SECRET" >/dev/null
  aws ecs update-service --region "$REGION" --cluster "$NAME" --service "$NAME-signin" --force-new-deployment >/dev/null 2>&1 || true
  say "\"step\": \"dashboard client secret\""
}

platform() {
  not_failed_over
  init
  # shellcheck disable=SC2046
  $TF apply -input=false -no-color -auto-approve $(vars) "-var=existing_records=$(existing_records)"
  say "\"step\": \"platform\""
  client_secret
}

# runs one task (the runner with a MODE, or migrate) and fails when it does not exit 0
run_task() {
  local family=$1 mode=${2:-}
  local subnets sg overrides arn code
  subnets=$($TF output -json subnets | tr -d '[] \n')
  sg=$($TF output -raw runner_security_group)
  overrides='{}'
  [ -n "$mode" ] && overrides="{\"containerOverrides\": [{\"name\": \"runner\", \"environment\": [{\"name\": \"MODE\", \"value\": \"$mode\"}]}]}"
  arn=$(aws ecs run-task --region "$REGION" --cluster "$NAME" --task-definition "$family" --launch-type FARGATE \
    --network-configuration "awsvpcConfiguration={subnets=[$subnets],securityGroups=[$sg],assignPublicIp=DISABLED}" \
    --overrides "$overrides" --query 'tasks[0].taskArn' --output text)
  aws ecs wait tasks-stopped --region "$REGION" --cluster "$NAME" --tasks "$arn"
  code=$(aws ecs describe-tasks --region "$REGION" --cluster "$NAME" --tasks "$arn" --query 'tasks[0].containers[0].exitCode' --output text)
  say "\"step\": \"task\", \"family\": \"$family\", \"mode\": \"${mode:-}\", \"exit\": \"$code\", \"task\": \"${arn##*/}\""
  [ "$code" = 0 ]
}

tasks() {
  not_failed_over
  init
  run_task "$NAME-migrate"
  run_task "$NAME-runner" dbinit
  run_task "$NAME-runner" apply
  # the door, and the developers' door when there is one (both read the keys the apply just made)
  local doors="$NAME-door" s
  aws ecs describe-services --region "$REGION" --cluster "$NAME" --services "$NAME-developer" \
    --query 'services[?status==`ACTIVE`].serviceName' --output text | grep -q developer && doors="$doors $NAME-developer"
  for s in $doors; do
    aws ecs update-service --region "$REGION" --cluster "$NAME" --service "$s" --force-new-deployment >/dev/null
  done
  aws ecs wait services-stable --region "$REGION" --cluster "$NAME" --services $doors
  say "\"step\": \"door\", \"stable\": true"
  roll_second
}

destroy() {
  init
  # The records' buckets and their guards (policy, public access block, encryption, versioning, Object Lock) leave the
  # state first, so the destroy does not take the guards off and then fail on a bucket whose objects are still locked.
  # They stay as they are until their retention ends; then empty and delete them by hand (README, Tear down).
  local kept
  kept=$($TF state list 2>/dev/null | grep -E '^aws_s3_bucket[a-z_]*\.records\[' || true)
  if [ -n "$kept" ]; then
    # shellcheck disable=SC2086
    $TF state rm $kept >/dev/null
    say "\"step\": \"records\", \"kept\": \"$(echo $kept | grep -oE 'aws_s3_bucket\.records\[[^]]*\]' | tr -d '"' | tr '\n' ' ')\""
  fi
  local r2
  r2=$( (second_door 2>/dev/null || true) | cut -d' ' -f1) # none once the platform is gone (a second destroy)
  # shellcheck disable=SC2046
  $TF destroy -input=false -no-color -auto-approve $(vars)
  # the secrets the jobs make at run time, which Terraform does not know: the agents' map (it holds the agents' keys) and
  # each issuer's keys (found live: they outlived a destroy). Deleted at once, without the recovery window.
  local region id
  for region in $(printf '%s\n' "$REGION" "$r2" | sort -u); do
    [ -n "$region" ] || continue
    for id in $(aws secretsmanager list-secrets --region "$region" --query "SecretList[?starts_with(Name, '$NAME/agents/') || starts_with(Name, '$NAME/jwks/')].Name" --output text); do
      aws secretsmanager delete-secret --region "$region" --secret-id "$id" --force-delete-without-recovery >/dev/null
      say "\"step\": \"run-time secret deleted\", \"secret\": \"$id\", \"region\": \"$region\""
    done
  done
  say "\"step\": \"destroy\""
}

# refuses while the database's copy is promoted (db_failover.sh writes the mark, db_failback.sh removes it)
not_failed_over() {
  if aws s3api head-object --bucket "$STATE" --key failover/promoted --region "$REGION" >/dev/null 2>&1; then
    echo "the database's copy is promoted (scripts/db_failover.sh): run scripts/db_failback.sh first" >&2
    exit 1
  fi
}

# the second region's door, when there is one: "<region> <cluster> <service>"
second_door() {
  $TF output -json second_region 2>/dev/null | python3 -c 'import json,sys; v=json.load(sys.stdin); print(v["region"], v["cluster"], v["door_service"]) if v else None'
}

roll_second() {
  local r c s
  read -r r c s <<< "$(second_door)" || true
  [ -n "${s:-}" ] || return 0
  aws ecs update-service --region "$r" --cluster "$c" --service "$s" --force-new-deployment >/dev/null
  aws ecs wait services-stable --region "$r" --cluster "$c" --services "$s"
  say "\"step\": \"second door\", \"region\": \"$r\", \"stable\": true"
}

# The upgrade lane, as on Google Cloud: the runner image and canary_door are new, the first region's door keeps the
# image it runs now; the migration, the admin service and the second region's door take the new one; the probe and the
# settings run; then the first region's door moves too.
upgrade() {
  not_failed_over
  init
  [ -n "$(second_door)" ] || { echo "the upgrade lane needs second_region (a door to try the new image on first)" >&2; exit 1; }
  local now new lane
  now=$($TF output -json images)
  images
  new=$(tr -d '\n' < "$IMAGES")
  lane=$(python3 -c 'import json,sys; n=json.loads(sys.argv[1]); o=json.loads(sys.argv[2]); n["door"]=o["door"]; print(json.dumps(n))' "$new" "$now")
  printf '%s\n' "$lane" > "$IMAGES"
  # shellcheck disable=SC2046
  $TF apply -input=false -no-color -auto-approve $(vars) "-var=existing_records=$(existing_records)" \
    "-var=canary_door=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["door"])' "$new")"
  say "\"step\": \"lane\", \"first region\": \"kept\""
  run_task "$NAME-migrate"
  aws ecs wait services-stable --region "$REGION" --cluster "$NAME" --services "$NAME-admin"
  local r c s
  read -r r c s <<< "$(second_door)"
  aws ecs wait services-stable --region "$r" --cluster "$c" --services "$s"
  run_task "$NAME-runner" probe
  run_task "$NAME-runner" apply
  say "\"step\": \"lane\", \"second region\": \"passed\""
  printf '%s\n' "$new" > "$IMAGES"
  platform
  tasks
}

plan() {
  not_failed_over
  init
  # shellcheck disable=SC2046
  $TF plan -input=false -no-color $(vars) "-var=existing_records=$(existing_records)"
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
