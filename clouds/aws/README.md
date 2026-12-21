# The AWS edition

OneDoorAI on AWS: the same door, rules, keys, usage records and eval gate as the Google Cloud, Azure and open editions,
built on AWS's own services. One region, two availability zones, private subnets only; a second region with failover when
`second_region` is set.

| Piece | On AWS |
|---|---|
| The door (what apps call) | ECS on Fargate, two tasks in two zones, behind an internal Application Load Balancer (HTTPS) at `door.<domain>` |
| Admin, migrate, runner | ECS: the admin service (reached by the runner only), LiteLLM's schema task, the runner task (config step, key step, eval gate, budgets, admin record) |
| Models | Amazon Bedrock (`bedrock` adapter), through the door's own task role: the catalogue's models only, in the allowed regions; no key anywhere |
| Guardrails | The open guards (`rules`, `presidio`) by default; Amazon Bedrock Guardrails (`bedrock-guardrails`) when chosen |
| Keys | AWS Secrets Manager (`aws-secrets-manager`): `<name>/<team>/llm-gateway-key`; the team's app may read the current value only |
| Database | RDS PostgreSQL 16: LiteLLM's keys, teams and spend, and the usage records (`postgres` cost sink) |
| Limits | ElastiCache Redis (TLS, AUTH), shared by the door's copies |
| Evidence, admin record | S3 with Object Lock (`s3` adapter), write-once |
| Schedules | EventBridge Scheduler: the drift check, budget levels, the admin record, the price check (`price_check`), the issuers' keys (agents by OIDC) |
| Alarms | CloudWatch: 5xx, an unhealthy door copy, database storage, a team at 80% of its budget |
| No internet route | no internet gateway, no NAT; VPC endpoints for Bedrock, Secrets Manager, Logs, ECR, STS and S3 |
| Deploys | `deploy-aws.yml` with GitHub's OIDC (no stored keys), from the settings repository's `gateway` environment (or its main branch, where the GitHub plan has no environments) |
| Dashboard (off unless `dashboard` is set) | the read-only dashboard in the private subnets, behind oauth2-proxy (`proxy` sign-in) and the customer's identity provider at `dashboard.<domain>`; the proxy alone runs in egress subnets with one NAT gateway |

OneDoorAI owns the door, not the roads to it: teams' apps may run in other VPCs, accounts or regions, and reach the door
through the customer's own networking (peering, Transit Gateway, PrivateLink). The platform lists the ranges allowed to
call it (`app_cidrs`); what an app needs is the door's address, its CA (`door_ca_pem`, `LLM_CA_PEM`) and its team's key.

### Bedrock Guardrails

Since 1.1.8 the platform makes its guardrails itself, as the Google Cloud edition makes its Model Armor templates:
a default one (when `guardrails` names `bedrock-guardrails` and no `bedrock_guardrail` of your own is given: medium
filters, prompt attacks on input, financial and government numbers and credentials blocked) and one per catalogue
`safety` rule set a team uses (the team's `safety:`), each published as version 1. Levels map from Model Armor's:
`LOW_AND_ABOVE` is Bedrock's HIGH, `MEDIUM_AND_ABOVE` MEDIUM, `HIGH` LOW. `bedrock_guardrail = { id, version }` still
uses your own as the default.

Off by default. Make the guardrail yourself (console or CLI), publish a version, and set `guardrails =
"rules,bedrock-guardrails"` and `bedrock_guardrail = { id = "<id>", version = "<n>" }`. The guards run in the order
listed and the first refusal wins, so a prompt the rules know is refused before Bedrock is asked. Any intervention
refuses the call, even where Bedrock would only mask the text: the door never passes on words it did not write. Bedrock
masks (ANONYMIZE) sensitive information in model answers only, so a question holding, say, an email address passes;
put a type on BLOCK to refuse it in questions as well.

On requests, Bedrock reads only the caller's words: the end user's and tools' messages, not the app's own system or
developer prompt (Bedrock's prompt-attack filter otherwise flags ordinary system prompts such as "You answer for
Example Retail"). The open guards still read everything, and answers are read whole. The eval gate's judge key
(`<team>_judge`) gets a guardrail of its own without the prompt-attack filter, because Inspect sends its grading
instructions as the user's message; every other filter still applies to it, and the candidate and scorecard calls stay
fully guarded, so the scorecard measures what apps get.

### Agents by OIDC

As on Google Cloud, an agent can sign in with its own identity instead of a copied key: list it in its team's file
(`agents: [{name, identity: {issuer, subject}, ...}]`), its issuer in the catalogue's `identity_issuers` with a
`door_audience`, and set `agent_issuers = ["<issuer name>"]`. The key step writes the agents' map to
`<name>/agents/map`; an hourly job (the runner in the egress subnets) publishes each issuer's keys to
`<name>/jwks/<issuer>`, and the door verifies tokens against those only (no internet route at the door; 503
identity_unavailable when nothing is published; alarms on a failed or stale refresh). The issuer can be Amazon Cognito,
an IAM Identity Center OIDC app, or any OIDC provider. Google service-account agents are for Google Cloud only.
Cost: the job runs about a minute an hour (Fargate, about US$1 a month) and uses the egress subnets' NAT gateway.

### People: the key desk and the developers' door

As on Google Cloud. **The key desk** (on when the settings put members on it, `keydesk: true`): one small service at
`keydesk.<domain>` where a person signs in with their company identity (an issuer with a `keydesk_audience`) and gets
their own key, nothing else. It reads only `<name>/<team>/llm-key-<handle>` of members on the desk, writes a write-once
audit object for every retrieval and refusal in the evidence bucket (so it needs `eval_gate`), holds no master key or
database address, and runs in the egress subnets to fetch its issuers' keys. **The developers' door**
(`developer_door = {}`): the door again, as `GATEWAY_ROLE=developer`, at `dev.<domain>`, for coding tools (Codex CLI,
Gemini CLI) with a person's own key; usage records say door `developers`. Cost: the key desk about US$9 a month
(0.25 vCPU, 0.5 GB, always on); the developers' door the same as a door copy (about US$36 a month at 1 vCPU, 2 GB).

### Keeping the words (capture)

As on Google Cloud, a team may keep the questions and answers of its calls when the catalogue approves it
(`capture.approved_teams`, `max_days`) and its file says `capture: {days: 30, readers: [...]}`. On AWS a reader is an
IAM role or user ARN. The door writes one line per question and per answer for those teams only; a log router beside
it (ECS FireLens, AWS for Fluent Bit pinned by digest, `gateways/litellm/aws/words`) takes those lines out of the
door's log stream, so they never reach CloudWatch Logs, and puts them in the bucket `<name>-words-<account>`, one
folder per team, deleted after the team's days and readable by its readers only (the door may write there, never
read). Deploy with `CAPTURE=on` so deploy.sh builds the router. Cost: S3 storage and requests at list price (pennies
for most teams); the router shares the door's task. Nothing is made when no team keeps its words.

### Your own keys and a data perimeter

Both off by default, as `cmek_keys` and `vpc_sc` on Google Cloud.

- `kms_keys = { "eu-north-1" = "arn:aws:kms:eu-north-1:<account>:key/<id>" }`: your own KMS key encrypts the
  database, Redis, every secret (the platform's and each team's keys), the records' buckets and the logs. The key's
  policy must let the account use it (and CloudWatch Logs, `logs.<region>.amazonaws.com`). The roles that read
  encrypted data get `kms:Decrypt` only through the service that holds it (`kms:ViaService`), and a team's app role
  only through Secrets Manager. A key in another region is refused. Cost: US$1 a month a key plus US$0.03 per 10,000
  requests.
- `data_perimeter = true`: every VPC endpoint lets only this account's identities through, and S3, Secrets Manager,
  ECR, Logs and STS reach only this account's resources (Bedrock's models belong to AWS, so its endpoint checks the
  caller only; ECR's image layers come from AWS's own bucket, allowed by name). No cost.

### A second region with failover (`second_region`)

Off by default, as the Google Cloud edition's second region. With it, the second region gets its own VPC (peered to the
first), VPC endpoints, internal load balancer, Redis and door tasks, and:

- **The address fails over in DNS.** AWS has no internal load balancer across regions, so `door.<domain>` is a pair of
  Route 53 failover records: the first region's load balancer while it has a healthy door copy, else the second's.
  Each record's health comes from its load balancer's healthy copies through a CloudWatch alarm (Route 53's own
  checkers cannot reach private addresses); with no copy left there is no data at all, which counts as unhealthy.
  Measured live: **about four minutes** from the last copy going to every call answered by the second region (3 min
  50 s of refused calls under steady load), and no failed call on the way back. Google Cloud's load balancer is
  quicker (1 call of 379). Apps' own security groups need 443 to both regions' door load balancers.

  *Why about four minutes, and the faster option not taken.* Route 53 cannot reach private addresses, so its health
  check reads the CloudWatch metric behind the alarm (the load balancer's healthy door copies), not the alarm's state.
  When the last copy goes, the load balancer stops publishing that metric altogether; Route 53 waits until it has had
  no data for its whole look-back window (about three to four minutes) before it calls the first region unhealthy, and
  apps then follow within the record's 60-second TTL. A faster design exists: an alias record with "evaluate target
  health" on the load balancer, where Route 53 reads the target groups itself (probably under a minute). It was not
  chosen because Route 53 then judges the whole load balancer: if any of its other services (admin, key desk,
  developers' door) has no healthy copy, the door would move to the second region too, though the door itself is
  well. A deliberate trade: a slower failover that only ever moves for the door.
- **One database, a copy in the second region** (`db_replica`, on by default with a second region). Every task reaches
  the database as `db.<domain>`. When the first region is lost, `scripts/db_failover.sh` promotes the copy, points
  `db.<domain>` at it and restarts the doors in both regions; `scripts/db_failback.sh` later copies both databases back
  (the runner's `MODE=dbcopy`), points the name back, restarts the doors and deletes the promoted copy; the next deploy
  makes a new one. In between, `deploy.sh` refuses plan, platform, tasks and upgrade. Keep the output
  (`terraform output -json db_failover`) somewhere you can reach when the first region is down. Measured live under
  steady load: failover 5 minutes, failback 4, **no failed call** in either. What is lost: in a real outage, the
  seconds of spend not yet copied. In a **drill** (the first database still up), the first database keeps taking
  writes during the promotion (about 5 minutes) and the failback replaces it with the copy, so that spend is lost, as
  is spend written to the copy in the ~30 seconds between the failback's dump and the restart.
- **Limits per region:** each region has its own Redis, so a team's per-minute limits are counted per region, as on
  Google Cloud. Budgets are in the database and shared.
- **Another region:** the door's secrets and each team's app key are copied there (Secrets Manager replicas, so an app
  there reads its key in its own region), the images too (ECR replication), and the platform's Bedrock guardrails are
  made there as well. With your own `certificate_arn` or `bedrock_guardrail`, give the second region's too. Teams that
  keep their words, and agents by OIDC, are served by one region or a second stack in the same region for now.
- **The key desk, the developers' door, the dashboard, the admin service and the jobs** stay in the first region.

`second_region.region` may be the first region: the second stack then runs beside the first. That proves the failover,
the database copy's promotion and failback, and the upgrade lane, in an account limited to one region; it does not
prove the delay between regions or the copying to another region.

```hcl
second_region = { region = "eu-west-1", availability_zones = ["eu-west-1a", "eu-west-1b"] }
```

Cost: about **US$0.30 an hour** more at the defaults, in Ireland (list prices checked 2026-12-16: door 2 x (1 vCPU,
3 GB) $0.108/h, 6 endpoints x 2 zones $0.132/h, load balancer $0.025/h, Redis and the database copy $0.017/h each) or
beside the first in Stockholm, two Route 53 health checks (about US$0.50
a month each, CloudWatch-alarm checks), the replicated secrets ($0.40 a month each), and $0.02 per GB across the
peering.

### The upgrade lane (`deploy.sh upgrade`)

As on Google Cloud: put a new digest in `gateways/litellm/LITELLM_IMAGE` and run `deploy.sh upgrade` (or the
`deploy-aws` workflow with `upgrade`). New images are built (the signature is verified first); the migration, the admin
service and the second region's door take the new door image (`canary_door`) while the first region keeps its own; the
runner checks LiteLLM still accepts the way keys are made (`MODE=probe`) and applies the settings. Only then does the
first region's door move. A failure stops the lane with the first region untouched. It needs `second_region`.

Tested live (2026-12-17): with a good image, the second door moved first and the first door six minutes later, after
the probe and the settings passed. With an image that could not start, the probe failed and the lane stopped; the first
door kept serving on the old image throughout, and ECS's deployment circuit breaker rolled the second door back by
itself. The admin service stays on the new image, restarting, so keys cannot be changed until you put things right:
fix the image, or go back to the earlier LiteLLM digest, and run `deploy.sh all` (or the workflow with `deploy`).

## What it costs (list prices, EU (Stockholm), checked 2026-12-16)

While it is up, at the defaults, about **US$0.35 an hour** (about US$8.40 a day), before model tokens:

| Item | Price | At the defaults |
|---|---|---|
| Fargate | $0.0445 per vCPU-hour, $0.0049 per GB-hour | door 2 x (1 vCPU, 3 GB) $0.118/h; admin (0.5 vCPU, 2 GB) $0.032/h; runner and migrate only while they run |
| VPC interface endpoints | $0.0105 per endpoint per zone per hour | 6 x 2 zones = $0.126/h, the largest item |
| Load balancer | $0.02394/h plus $0.0076 per LCU-hour | about $0.031/h |
| RDS PostgreSQL db.t4g.micro | $0.016/h | plus about $2.30 a month for 20 GB |
| ElastiCache cache.t4g.micro | $0.016/h | |
| Secrets Manager | $0.40 per secret per month | 6 platform secrets + 1 per team key |
| Models | Nova Micro $0.038 / $0.152, Nova Lite $0.065 / $0.26 per million input / output tokens | pennies for tests |

The dashboard, when on, adds about **US$0.10 an hour** (about US$70 a month): a NAT gateway $0.046/h plus $0.046 per GB,
its public IPv4 address $0.005/h, the dashboard task (0.5 vCPU, 2 GB) $0.032/h, the sign-in task (0.25 vCPU, 0.5 GB)
$0.014/h, and two secrets.

Tear it down the same day after a test. The records' buckets stay until their Object Lock retention ends (use
`evidence_retention_days = 1` on a test platform and write down the date).

## Deploy

1. Once per account: `clouds/aws/scripts/bootstrap.sh` (the state bucket, the image repositories).
2. Settings: a folder like `settings/aws-example` (teams with `cloud: aws`, Bedrock models, the AWS adapters).
3. `clouds/aws/scripts/deploy.sh all`: verifies LiteLLM's image signature (cosign, BerriAI's release workflow; it
   refuses to build otherwise; cosign 3 or newer, as 2.x cannot read the new signature format; `COSIGN` names another
   command, such as a container, where cosign is not installed),
   builds and pushes the door and runner images, applies `clouds/aws/platform`,
   runs LiteLLM's migration, makes the usage database (`MODE=dbinit`), applies the settings and keys (`MODE=apply`),
   then rolls the door. Or run the `deploy-aws` workflow, which does the same with the deploy role.
4. An app calls `https://door.<domain>/v1` with its team's key, read from its secret with its role.

Settings that change the platform: `platform.tfvars` (`PLATFORM_TFVARS`), for example `door_count`, `guardrails`,
`bedrock_guardrail`, `eval_gate`, `evidence_retention_days`, `app_cidrs`, `alarm_email`, `github_repository`,
`deletion_protection`, `dashboard`.

### The dashboard

AWS has no Identity-Aware Proxy, so the dashboard uses the open edition's sign-in: oauth2-proxy with the customer's own
OIDC provider (Entra ID, Okta, Google, Cognito, ...).

1. At the provider, make an OIDC client with the callback `https://dashboard.<domain>/oauth2/callback` and the scopes
   `openid email profile`.
2. In `platform.tfvars`: `dashboard = { oidc_issuer = "https://...", client_id = "...", email_domains = ["example.com"] }`
   (optional: `cpu`, `memory`, `days`; `allowed_group` lets only that group's members in, when the provider puts group
   IDs in a `groups` claim; `email_claim` names the claim checked against `email_domains`, default `email`: with Entra
   ID use `preferred_username`, since users without a mailbox have no `email` claim).
3. Deploy with `DASHBOARD=on DASHBOARD_CLIENT_SECRET=...`: the images step builds the dashboard (settings and Git
   history baked in) and copies oauth2-proxy (the pinned digest of `local/compose.yaml`) into ECR; after the apply,
   `deploy.sh` puts the client secret into Secrets Manager itself, so it is never in a plan or the state. From GitHub:
   the variable `DASHBOARD` (`on`) and the secret `DASHBOARD_CLIENT_SECRET` in the `gateway` environment. Run
   `bootstrap.sh` again first on an account bootstrapped before the dashboard (it makes `<name>/dashboard` and
   `<name>/signin`).

What it makes: egress subnets whose only way out is one NAT gateway (in the first zone, through public subnets and an
internet gateway) for the sign-in task; the sign-in task (no AWS permissions) behind the load balancer's host rule for
`dashboard.<domain>`; the dashboard task in the private subnets, reachable from the sign-in task only (security group,
and `DASHBOARD_PROXY_FROM` = the egress subnets), reading usage with the read-only database user and the evidence with
GetObject and ListBucket. The door's subnets keep no route out. People in other e-mail domains sign in at the provider
and are refused (403); narrow it to named people by assigning the app at the provider.

### Deploying from GitHub (no stored keys)

1. Once per account, by a role allowed `iam:CreateOpenIDConnectProvider` (an administrator): GitHub's OIDC provider.

       aws iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com \
         --client-id-list sts.amazonaws.com

2. `github_repository = "<owner>/<repository>"` in `platform.tfvars`, then one `deploy.sh platform` from a laptop: it
   makes the role `<name>-deploy`, which only that repository's `gateway` environment may take. If
   `gh api repos/<owner>/<repository>/actions/oidc/customization/sub` shows `"use_immutable_subject": true` (new
   repositories), also set `github_subject_prefix` to its `sub_claim_prefix` (`repo:<owner>@<id>/<repository>@<id>`):
   the token then names the owner and repository by ID, and the role must match it.
3. In the repository: an environment named `gateway` (with required reviewers, and only the branches that deploy),
   the secret `AWS_DEPLOY_ROLE` (the role's ARN, output `deploy_role`) and the variables `SETTINGS_DIR`,
   `PLATFORM_TFVARS`, `AWS_REGION`.
   Where your GitHub plan has no environments (private repositories on GitHub Free): set `github_environment = ""`
   instead, so the role accepts only the repository's main branch (as the Google Cloud edition does), put the secret
   and variables on the repository itself, and pass `environment: ""` from your `deploy.yml`.
4. Run `deploy-aws`. The logs mask the account number. Tear down from a laptop: a destroy run by the deploy role
   would delete that role partway through.

The deploy role applies the whole platform, as the Google Cloud edition's deployer does: AWS's `PowerUserAccess`, IAM
only on roles and policies named `<name>-*`, never on itself (a change to its own trust or policy is applied from a
laptop), and only in your region (`us-east-1` for global services). Protect the `gateway` environment with reviewers:
whoever can run it can change the platform.

## Tear down

`clouds/aws/scripts/deploy.sh destroy` (with `deletion_protection = false` applied first). Then check that nothing is
left: no ECS cluster, load balancer, database, Redis, endpoints or secrets named `<name>`. Destroy also deletes the
secrets the door makes while it runs (`<name>/agents/...` and `<name>/jwks/...`, in both regions), which Terraform does
not know about. Running destroy again on an empty platform is safe. The state bucket and image repositories (bootstrap)
are deleted by hand when the account is done.

The records' buckets (`<name>-evidence-<account>`, `<name>-audit-<account>`) are not destroyed: their objects are locked
for `evidence_retention_days`. `destroy` takes them out of Terraform's state first, so they keep their policy, public
access block, encryption and Object Lock. A later `deploy.sh platform` takes a bucket that is still there back into the
state. When the retention has ended, delete every object version, then the bucket:

    aws s3api list-object-versions --bucket <bucket> --query '{Objects: Versions[].{Key: Key, VersionId: VersionId}}' \
      --output json > /tmp/versions.json && aws s3api delete-objects --bucket <bucket> --delete file:///tmp/versions.json
    aws s3api delete-bucket --bucket <bucket>

## Tests

`terraform -chdir=clouds/aws/platform test` plans the platform offline with mock providers: the defaults, the door's role
fenced to the catalogue's Bedrock models, Bedrock Guardrails when chosen, the eval gate's bucket, every switch off, the
deploy role, and what is refused (a DRAFT guardrail, images not pinned by digest). The adapters' tests are in
`tests/test_aws_adapters.py`; the config step's Bedrock rows in `gateways/litellm/config/tests/aws.tftest.hcl`.
