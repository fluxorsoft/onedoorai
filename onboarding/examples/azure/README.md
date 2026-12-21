# The Azure edition

To run this organisation's OneDoorAI on Azure instead of Google Cloud:

1. Copy `catalogue.yaml` and `teams/` from here into `settings/` (Azure OpenAI in Sweden Central; change the models,
   regions and prices to yours), and `platform.azure.json` into `settings/` (the platform's choices:
   `clouds/azure/platform/main.tf` in the gateway lists them all; `github_repository` is this repository).
2. In your subscription, once: the subscription's owner makes the three resource groups and the build identity (the
   gateway's `clouds/azure/README.md`, "Deploy"); then, from an admin machine, the gateway's
   `clouds/azure/scripts/bootstrap.sh` (the state account and the registry) and `deploy.sh platform` with this tfvars
   file, which makes the GitHub deploy identity (see "Deploying from GitHub" there). The owner gives that identity the
   same limited role-assignment right as the build identity.
3. Here: the repository variable `ONEDOORAI_CLOUD` = `azure`; in the environment **gateway** the secrets
   `AZURE_CLIENT_ID` (the platform's output `deploy_identity`), `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID`, and the
   variables `AZURE_REGION` and `PLATFORM_TFVARS` = `settings/platform.azure.json` (and `DASHBOARD`, with the secret
   `DASHBOARD_CLIENT_SECRET`, when you use the dashboard). Where your GitHub plan has no environments (private
   repositories on GitHub Free): `"github_environment": ""` in `platform.azure.json`, the secrets and variables on the
   repository itself, and `environment: ""` in `deploy.yml`; the deploy identity then accepts only the main branch.

Then the workflows are the same as on Google Cloud: `plan.yml` checks every pull request, `deploy.yml` deploys each
merge (images, platform, jobs), and `evals.yml`, `scorecard.yml` and `model-watch.yml` run the eval gate as the runner
job inside your network, with the evidence in the evidence container. Tear down from an admin machine
(`deploy.sh destroy`), not from `deploy.yml`: the deploy identity is part of what is torn down.
