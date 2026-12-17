# The AWS edition

To run this organisation's OneDoorAI on AWS instead of Google Cloud:

1. Copy `catalogue.yaml` and `teams/` from here into `settings/` (Amazon Nova through Bedrock's EU profiles; change the
   models, regions and prices to yours), and `platform.aws.json` into `settings/` (the platform's choices:
   `clouds/aws/platform/variables.tf` in the gateway lists them all; `github_repository` is this repository).
2. In your AWS account, once, from a laptop with an administrator role: the gateway's
   `clouds/aws/scripts/bootstrap.sh` (the state bucket and the image repositories), then `deploy.sh platform` with
   this tfvars file, which makes the GitHub deploy role (see the gateway's `clouds/aws/README.md`, "Deploying from
   GitHub").
3. Here: the repository variable `ONEDOORAI_CLOUD` = `aws`; in the environment **gateway** the secret
   `AWS_DEPLOY_ROLE` (the role's ARN, from the platform's output `deploy_role`) and the variables `AWS_REGION` and
   `PLATFORM_TFVARS` = `settings/platform.aws.json` (and `DASHBOARD`, `CAPTURE` when you use them).
   Where your GitHub plan has no environments (private repositories on GitHub Free): `"github_environment": ""` in
   `platform.aws.json`, the secret and variables on the repository itself, and `environment: ""` in `deploy.yml`; the
   deploy role then accepts only the main branch.

Then the workflows are the same as on Google Cloud: `plan.yml` checks every pull request, `deploy.yml` deploys each
merge (images, platform, tasks), and `evals.yml`, `scorecard.yml` and `model-watch.yml` run the eval gate as the
runner task inside your VPC, with the evidence in the S3 evidence bucket.
