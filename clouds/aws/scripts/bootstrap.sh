#!/usr/bin/env bash
# Once per account and platform name: what the platform's Terraform needs before its first plan.
#   - the state bucket <name>-state-<account> (versioned, encrypted, private): the platform's state, and the config
#     step's under config/ (the runner, STATE_BACKEND=s3)
#   - the image repositories <name>/door, <name>/runner, <name>/dashboard, <name>/signin and <name>/words in ECR (immutable tags, scanned on push)
#
#   AWS_PROFILE=<profile> NAME=onedoorai REGION=eu-north-1 clouds/aws/scripts/bootstrap.sh
#
# Safe to run again: what exists is kept. Needs a role that may make S3 buckets and ECR repositories named <name>-*.
set -euo pipefail
NAME=${NAME:-onedoorai}
REGION=${REGION:-eu-north-1}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
STATE="${NAME}-state-${ACCOUNT}"
say() { printf '{"message": "bootstrap", "step": "%s", "name": "%s"}\n' "$1" "$2"; }

if ! aws s3api head-bucket --bucket "$STATE" --region "$REGION" 2>/dev/null; then
  aws s3api create-bucket --bucket "$STATE" --region "$REGION" --create-bucket-configuration "LocationConstraint=$REGION" >/dev/null
  say "state bucket made" "$STATE"
fi
aws s3api put-bucket-versioning --bucket "$STATE" --versioning-configuration Status=Enabled
aws s3api put-bucket-encryption --bucket "$STATE" --server-side-encryption-configuration \
  '{"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]}'
aws s3api put-public-access-block --bucket "$STATE" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-tagging --bucket "$STATE" --tagging "TagSet=[{Key=project,Value=$NAME}]"
say "state bucket ready" "$STATE"

for repo in door runner dashboard signin words; do
  if ! aws ecr describe-repositories --repository-names "$NAME/$repo" --region "$REGION" >/dev/null 2>&1; then
    aws ecr create-repository --repository-name "$NAME/$repo" --region "$REGION" --image-tag-mutability IMMUTABLE \
      --image-scanning-configuration scanOnPush=true --tags "Key=project,Value=$NAME" >/dev/null
    say "image repository made" "$NAME/$repo"
  fi
done
echo "{\"message\": \"bootstrap\", \"state_bucket\": \"$STATE\", \"registry\": \"$ACCOUNT.dkr.ecr.$REGION.amazonaws.com\"}"
