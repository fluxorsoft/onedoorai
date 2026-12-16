#!/usr/bin/env bash
# Deploys the AWS edition, in order: the images, the platform, LiteLLM's schema, the usage database, the settings and
# keys, then a new door. Run from the repository's root, with a role that may do all of it (the build role, or the
# GitHub deploy role through deploy-aws.yml).
#
#   AWS_PROFILE=<profile> NAME=onedoorai REGION=eu-north-1 SETTINGS_DIR=settings/aws-example \
#     PLATFORM_TFVARS=platform.tfvars clouds/aws/scripts/deploy.sh [images|platform|tasks|all|destroy]
#
#   images     build the door and runner images, push them to ECR, write their digests to /tmp/<name>-images.json
#   platform   terraform apply of clouds/aws/platform (state in the bootstrap's bucket)
#   tasks      migrate, dbinit, then the runner's apply (the config step and the key step), then a new door
#   all        the three above
#   destroy    terraform destroy of the platform (the records' buckets are kept until their retention ends)
set -euo pipefail
NAME=${NAME:-onedoorai}
REGION=${REGION:-eu-north-1}
SETTINGS_DIR=${SETTINGS_DIR:-settings/example}
WHAT=${1:-all}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REGISTRY="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
STATE="${NAME}-state-${ACCOUNT}"
IMAGES=/tmp/${NAME}-images.json
LITELLM_IMAGE=$(cat gateways/litellm/LITELLM_IMAGE)
TF="${TERRAFORM:-terraform} -chdir=clouds/aws/platform" # TERRAFORM: another command (a container) where providers cannot run
say() { printf '{"message": "deploy", %s}\n' "$1"; }

images() {
  aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY" >/dev/null
  tag=$(git rev-parse --short=12 HEAD)$( [ -z "$(git status --porcelain)" ] || echo "-dirty-$(date +%s)")
  docker build -q -f gateways/litellm/open/Dockerfile --target door --build-arg "LITELLM_IMAGE=$LITELLM_IMAGE" \
    -t "$REGISTRY/$NAME/door:$tag" . >/dev/null
  docker build -q -f gateways/litellm/runner/Dockerfile --build-arg AWS=on --build-arg GATE=on --build-arg BASE=python:3.13-slim \
    --build-arg "SETTINGS_DIR=$SETTINGS_DIR" -t "$REGISTRY/$NAME/runner:$tag" . >/dev/null
  for r in door runner; do docker push -q "$REGISTRY/$NAME/$r:$tag" >/dev/null; done
  door=$(docker inspect --format '{{index .RepoDigests 0}}' "$REGISTRY/$NAME/door:$tag")
  runner=$(docker inspect --format '{{index .RepoDigests 0}}' "$REGISTRY/$NAME/runner:$tag")
  printf '{"door": "%s", "runner": "%s"}\n' "$door" "$runner" > "$IMAGES"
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

platform() {
  init
  # shellcheck disable=SC2046
  $TF apply -input=false -no-color -auto-approve $(vars) "-var=existing_records=$(existing_records)"
  say "\"step\": \"platform\""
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
  init
  run_task "$NAME-migrate"
  run_task "$NAME-runner" dbinit
  run_task "$NAME-runner" apply
  aws ecs update-service --region "$REGION" --cluster "$NAME" --service "$NAME-door" --force-new-deployment >/dev/null
  aws ecs wait services-stable --region "$REGION" --cluster "$NAME" --services "$NAME-door"
  say "\"step\": \"door\", \"stable\": true"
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
  # shellcheck disable=SC2046
  $TF destroy -input=false -no-color -auto-approve $(vars)
  say "\"step\": \"destroy\""
}

case "$WHAT" in
  images) images ;;
  platform) platform ;;
  tasks) tasks ;;
  all) images; platform; tasks ;; # one after another, not a && chain: bash ignores set -e inside a function called in one
  destroy) destroy ;;
  *) echo "usage: deploy.sh images|platform|tasks|all|destroy" >&2; exit 2 ;;
esac
