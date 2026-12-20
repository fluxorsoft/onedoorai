# OneDoorAI: onboarding

This organisation's settings for [OneDoorAI](https://github.com/fluxorsoft/onedoorai) (formerly llm-gateway): which release runs, which models and
places are allowed, and one file per team. The gateway's code stays in its own repository; nothing here is code.

Make a **private** repository from this folder: its settings name projects, and its workflow logs show them.

| Path | What it is | Who changes it |
|---|---|---|
| `GATEWAY_VERSION` | The release this organisation runs (also on the `uses:` and `version:` lines of every workflow that calls the gateway's: `deploy.yml`, `evals.yml`, `scorecard.yml`, `model-watch.yml`) | Platform team |
| `settings/evidence/` | Evidence summaries from the eval gate, added by its bot pull requests, never edited (governed evaluation) | The gate |
| `examples/evals/` | An example eval team, suites and catalogue block, read only once copied into `settings/` | Platform team |
| `settings/catalogue.yaml` | Approved models, places, residency rules and limits | Platform team, with security |
| `settings/platform.json` | The platform's choices: address, alerts, admins, size, switches (`variables.tf` in the gateway lists them all) | Platform team |
| `settings/teams/<team>.yaml` | One file per team | Platform team writes it; the team's owner approves |
| `.github/ISSUE_TEMPLATE/team-request.yml` | The request form an app team fills in | Platform team |

## Workflows

![Your onboarding repository: every workflow, and when it runs](https://raw.githubusercontent.com/fluxorsoft/onedoorai/v1.1.9/docs/images/15-onboarding-workflows.png)

| Workflow | When | Does |
|---|---|---|
| `plan.yml` | every pull request | checks the settings against every rule, offline; a broken rule fails it, with every reason |
| `deploy.yml` | merge to main; or by hand (`plan`, `apply`, `settings`, `checks`, `upgrade`, `destroy`) | calls the gateway's own workflow at the pinned release |
| `release-watch.yml` | Mondays 06:00 UTC | opens an issue when a newer gateway release is out (a pull request with a `RELEASE_WATCH_TOKEN` secret) |
| `rotate.yml` | Mondays 07:00 UTC | opens a pull request for the next key-rotation step of each team that is due |
| `model-watch.yml` | Mondays 08:00 UTC | opens an issue for each model within 30 days of its review date, naming the teams that use it; with `replaced_by:`, tests the replacement and comments on the issue |
| `evals.yml` | after each settings deploy | the eval gate for what the change needs; a bot pull request with every outcome. Inert without an `evals:` block |
| `scorecard.yml` | Mondays 09:00 UTC | the guardrail scorecard for every model whose suites name it. Inert without one |

Governed evaluation (OneDoorAI 1.1.3 and later) is off until you turn it on: `examples/evals/catalogue-evals.yaml` says
how (an eval team, suites, `schema: 3`, and `eval_gate` in `settings/platform.json`). It needs "Allow GitHub Actions to
create and approve pull requests", and a repository variable `GATE_PACKAGES` for any package your suites' tasks need
(for example `inspect_evals==<version>`). The gateway's [evaluating guide](https://github.com/fluxorsoft/onedoorai/blob/main/docs/EVALUATING.md#end-to-end-from-candidate-to-approval-re-test-and-scorecard)
walks through a candidate, its approval, a re-test and the scorecard.

`deploy.yml` signs in to Google Cloud without a stored key: in your GitHub environment `gateway`, GitHub's OIDC token for
the job is exchanged (workload identity federation) for a short-lived token of the deployer service account. What each
action runs:

![deploy.yml: what each action runs](https://raw.githubusercontent.com/fluxorsoft/onedoorai/v1.1.9/docs/images/16-deploy-actions.png)

## On AWS

The same repository runs the AWS edition: set the repository variable `ONEDOORAI_CLOUD` to `aws` and follow
[examples/aws/README.md](examples/aws/README.md). `deploy.yml` then calls the gateway's `deploy-aws.yml` (signing in
to AWS with GitHub's OIDC token, no stored key), and the eval gate workflows run the gate as a task inside your VPC.

## On Azure

The same repository runs the Azure edition: set the repository variable `ONEDOORAI_CLOUD` to `azure` and follow
[examples/azure/README.md](examples/azure/README.md). `deploy.yml` then calls the gateway's `deploy-azure.yml`
(signing in to Azure with GitHub's OIDC token through a managed identity's federated credential, no stored secret), and
the eval gate workflows run the gate as a job inside your network.

## Set up

1. Make this repository from the folder, private. Turn on "Allow GitHub Actions to create and approve pull requests", in the organisation's settings first if it has one.
2. Run the gateway's `clouds/gcp/scripts/bootstrap.sh` with `GITHUB_REPO=<this repository>` and `GITHUB_ENVIRONMENT=gateway`.
3. Create the environment **gateway** here: only `main`, with reviewers, and the variables the bootstrap prints.
4. Protect `main`: pull requests only, `plan.yml` must pass, and a code owner per team file (`.github/CODEOWNERS`).

**On GitHub Free**, private repositories have no environments and no branch protection. Run the bootstrap with
`GITHUB_ENVIRONMENT=""`, set `environment: ""` in `deploy.yml`, and put the variables on the repository: keyless sign-in
then works only from `main`, so **anyone who can write to `main` can deploy**. Keep that list short, or use a paid plan.

## How a team joins

1. The app team opens an issue from **Request access to the LLM gateway**.
2. The platform team writes `settings/teams/<team>.yaml` from it and opens a pull request.
3. The team's owner approves it; `plan.yml` passes; the platform team merges.
4. `deploy.yml` applies the settings and runs the checks as the team.
5. The team's app reads its key from the secret in its own project and calls the one address.
