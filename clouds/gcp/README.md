# The Google Cloud edition

OneDoorAI on Google Cloud: the same door, rules, keys, usage records and eval gate as the AWS, Azure and open editions,
built on Google Cloud's own services. Two regions behind one private address, with automatic failover; each team's
model calls run in, and are billed to, the team's own Google Cloud project.

![OneDoorAI on Google Cloud](../../docs/images/1-architecture.png)

| Piece | On Google Cloud |
|---|---|
| The door (what apps call) | Cloud Run in two regions behind a cross-region internal load balancer (HTTPS), one private name in Cloud DNS |
| Admin, runner | Cloud Run: the admin service (Cloud Run IAM decides who), the runner job (config step, key step, eval gate, budgets, admin record) |
| Models | Vertex AI (`vertex` adapter) in each team's own project, through the door's identity, which may predict only; Gemini API (`gemini`) when chosen |
| Guardrails | Model Armor (`model-armor`) on every message and every answer, through private endpoints; the open guards (`rules`, `presidio`) when chosen |
| Keys | Secret Manager in each team's project, readable only by the team's app (`llm-app`) |
| Database | Cloud SQL for PostgreSQL, private address, backups; a copy in the other region with `db_replica` |
| Limits | Memorystore for Redis in each region (TLS, password) |
| Usage records | Cloud Logging, into BigQuery (`bigquery` cost sink): cost by team, project, model and location |
| Evidence, admin record | Cloud Storage with a retention policy (`gcs` adapter), write-once |
| Schedules | Cloud Scheduler: budgets hourly, drift and the admin record daily, the price check weekly |
| Alerts | Cloud Monitoring: models, Redis, Model Armor, drift, the database |
| No internet route | no NAT; Private Google Access and private endpoints for the `eu` model location and Model Armor |
| Deploys | `deploy.yml` with GitHub's OIDC (workload identity federation, no stored keys), from the settings repository's `gateway` environment (or its main branch) |

- [Start](#start)
- [Who may do what (IAM)](#who-may-do-what-iam)
- [Model Armor](#model-armor)
- [When something is down](#when-something-is-down)
- [Run it](#run-it)
- [Choose](#choose)
- [What it costs](#what-it-costs)
- [Security](#security)

## Start

You need a gateway project, one project per team, and an owner of all of them for the bootstrap.

```bash
# 1. once: APIs, the state bucket, the image repository, and a keyless identity for GitHub Actions
PROJECT=my-gateway TEAM_PROJECTS="orders-project support-project" GITHUB_REPO=owner/repo \
  REGION=europe-west2 clouds/gcp/scripts/bootstrap.sh
```

2. In GitHub, create the environment **`gateway`**: allow only the `main` branch, add reviewers, and set these variables
   (the bootstrap prints the first three):

| Variable | Example |
|---|---|
| `GCP_PROJECT`, `GCP_IDENTITY`, `GCP_PROVIDER` | printed by the bootstrap |
| `GCP_REGION` | `europe-west2` |
| `SETTINGS_DIR` | `settings/mycompany` (default `settings/example`) |
| `PLATFORM_TFVARS` | JSON of [clouds/gcp/platform/variables.tf](../../clouds/gcp/platform/variables.tf): `{"domain": "llm.example.internal", "alert_email": "llm-team@example.com", "admin_members": ["group:llm-admins@example.com"]}` |
| `APP_MEMBERS` | JSON: who may open the example apps |
| `EXAMPLE_PROJECTS` | only with the example settings: `{"orders-project-id": "...", "support-project-id": "..."}` |

3. Run the **deploy** workflow:

| Action | Does |
|---|---|
| `plan` | verifies and builds the images, shows what step 1 would change |
| `apply` | step 1 (Google Cloud), step 2 (LiteLLM's settings), the example apps, then the checks |
| `settings` | a settings change only: the gateways and apps are not redeployed |
| `checks` | runs the checks again, as each team |
| `destroy` | removes everything |

The first apply takes about 20 minutes, most of it Cloud SQL. `destroy` ends with an error about subnets: Cloud Run
keeps their addresses for an hour or two. Everything that costs money is gone by then; run it again later.

> Workflow logs show project ids. Keep the repository you deploy from private.

**Two steps, two states.** Step 1 (`clouds/gcp/platform`) is Google Cloud, applied by GitHub. Step 2
(`gateways/litellm/config`) is LiteLLM's models, teams and keys, through
[LiteLLM's provider](https://github.com/BerriAI/terraform-provider-litellm). It is applied by the **runner**, a Cloud Run
job inside the network, so the admin service is never public and GitHub never holds the master key.

![Configure](../../docs/images/3-configure.png)

## Who may do what (IAM)

Every secret, who writes it and who reads it, and every identity, are on page 6 of the diagrams:

![Secrets and identities](../../docs/images/6-secrets.png)

| Identity | In the gateway project | In a team's project |
|---|---|---|
| Gateway (`<name>-gateway`), also the developers' door | read its secrets, call Model Armor | **predict only** (`aiplatform.endpoints.predict`), through a custom role |
| Admin service (`<name>-admin`) | read its secrets | nothing: it cannot call a model |
| Runner (`<name>-runner`) | read the master key, call the admin service, its own state bucket; write the agents' map and the admin record; read usage and billing (price check) | write the team's key, and each person's, to their own secrets; disable a removed key's values |
| Scheduler identities (`-scheduler`, `-budgets`, `-pricecheck`, `-audit`) | start the runner with one mode | nothing |
| The team's app (`llm-app`) | nothing | read the team's one secret. **No model access** |
| A member | nothing | read their own `llm-key-<handle>` |
| An agent's identity | nothing: its Google ID token is accepted by the gateway | nothing |
| People in `admin_members` | open the admin service (Cloud Run IAM), then log in to LiteLLM | nothing |
| GitHub Actions (`<name>-github`) | deploy, from one repository (and its `gateway` environment where the plan has environments) | deploy the rows above; with `VPC_SC_POLICY`, edit perimeters in that policy |

An app that calls the model API directly with its own identity gets a 403. A team's key cannot name another team's
model. Two teams' networks are each peered to the gateway's, and not to each other.

## Model Armor

**Why a guardrail of our own.** LiteLLM's Model Armor guardrail (1.108.15) shows Model Armor only the last block of user
messages, and takes a check that was skipped for a pass. Ours ([armor.py](../../src/onedoorai/litellm/armor.py)) is a small class on
top of it:

| | Read by Model Armor |
|---|---|
| Sent | every message (system, developer, user, assistant, tool), tool calls, the app's tools, the response format, stop words, embeddings input |
| Answered | the text, the model's reasoning, and tool calls, as one |

The call is refused when Model Armor cannot be reached, when it did not run or skipped any filter, or when the request is
longer than 120,000 characters (`ARMOR_MAX_CHARACTERS`): Model Armor skips its injection check above 65,536 tokens. If a
LiteLLM upgrade changes the class ours stands on, the gateway does not start until someone has looked.

**What a request may hold.** Text, and the app's own functions as tools. Pictures, sound and files are refused, as Model
Armor is shown text here; so are the provider's tools (web search, opening an address, running code), which act from the
provider's side, where this network's walls do not reach.

**Streaming.** Because the whole answer is checked, a streamed answer arrives at once, after the check. That is the
price of checking answers: text already sent cannot be taken back.

## When something is down

![Failover](../../docs/images/5-failover.png)

| | Measured on a real deployment |
|---|---|
| A region's gateway fails its readiness | traffic moved to the other region and back; 1 of 379 calls failed, during a 35-second database restart |
| A release that is not ready | never gets traffic; the old one keeps serving |
| The `eu` model location is cut off | the team with `eu, global` is served from `global`; the `eu`-only team gets an error and never leaves the EU |
| The first call to a dead location | waits for `timeout_seconds` (45), then the location rests for two minutes |
| The alert for it | open about four minutes after the first failure |

**Know these:**

- **There is one database.** While it is down, keys cannot be checked and calls are refused. See
  [a database replica](#a-database-replica).
- **The `eu` location is reached through a private endpoint in an EU region.** A region outside the EU (London) depends on
  the EU one for it. For EU residency that survives a region, use two EU regions, for example `europe-west1` and
  `europe-west4`.
- **The gateway itself processes prompts in its own region**, and so does Model Armor. For strict EU processing, run both
  gateways in the EU.
- **Limits are counted in each region's Redis**, so 60 a minute can allow 120 across two regions. Budgets are in the
  database and written every 10 seconds, so a team can go slightly over.
- **If Redis fails, calls go on** and limits are counted per instance. There is an alert for it.

## Run it

**Rotate a key** with no gap: `keys: [1, 2]`, run `settings`, restart the app (it now reads 2), then `keys: [2]`. Both
work in between; the old one answers 401 at the end. Keys expire after `key_days`: rotate before that.

**Open the admin UI.** Give people access with `admin_members`, then, from a machine that can reach it
(`admin_public_ingress` allows that from outside the network; IAM still applies):

```bash
pip install onedoorai
onedoorai admin --url "$(terraform -chdir=clouds/gcp/platform output -raw admin_url)"
# http://127.0.0.1:9000/ui/  user: admin  password: the <name>-master-key secret
```

Look, and change settings in Git: the daily drift check (`drift_check`) finds changes made by hand, alerts, and the next
apply puts them back. For production, make a named admin in LiteLLM and set
`general_settings.disable_env_credential_login: true`, so the master key is not a login.

| Team | One request |
|---|---|
| ![Team](../../docs/images/ui-team-detail.png) | ![Request](../../docs/images/ui-log-detail.png) |

**Cost by team** in BigQuery (one line per call; no prompts):

```sql
select jsonPayload.llm_usage.team, jsonPayload.llm_usage.project, jsonPayload.llm_usage.location,
       count(*) calls, round(sum(jsonPayload.llm_usage.cost_usd), 2) usd
from `my-gateway.llmgw_usage.run_googleapis_com_stdout`
where jsonPayload.llm_usage.ok group by 1, 2, 3 order by usd desc
```

**Alerts:** models failing in a location; Redis failing; Model Armor failing; requests with fields that are not allowed;
the settings run failing or finding changes; gateway 5xx; the database down.

**Upgrade LiteLLM:** read what changed in its Model Armor guardrail, then put a new digest in [LITELLM_IMAGE](../../gateways/litellm/LITELLM_IMAGE) and the same version in
[gateways/litellm/config](../../gateways/litellm/config/main.tf), then run the `upgrade` action: one region first ([OPERATIONS](../../docs/OPERATIONS.md)). The signature is verified, the migration runs first, and an
unready revision gets no traffic. Pin digests of the LTS line, and let a release age about a week unless it fixes a
security fault: on 21 October 2026 the `latest` and `main-stable` tags briefly carried malware. Roll back by reverting the commit, if the
migration allows it: take a database backup first.

**Turn a team off now:** block its key or team in the admin UI, then remove its file.

## Choose

| Setting | Trial (the default) | Production |
|---|---|---|
| `size.db_tier`, `db_connections` | `db-g1-small`, 50 | `db-custom-2-7680`, 400 |
| `size.db_regional` | false | true: survives a zone |
| `size.redis_ha` | false | true |
| `size.gateway_maximum` | 3 | by load: each instance uses 5 database connections; the plan checks the sum |
| `certificate_ids` | none: a private CA is made (its key is in the Terraform state) | your Certificate Manager certificates, scope `ALL_REGIONS` |
| `deletion_protection` | set false for a trial | true (the default) |
| `drift_check`, `alert_email` | off | on |
| `regions` | two | two; both in the EU for EU residency |

### A database replica

`db_replica` makes a copy in the second region; `clouds/gcp/scripts/db_failover.sh` promotes it and points
`db.<name>.internal` at it; `db_failback.sh` brings the data home and the next apply makes a new copy; plans refuse in
between, so an apply cannot replace the live database ([OPERATIONS](../../docs/OPERATIONS.md)). You run the failover yourself, and recent
writes can be lost (replication is asynchronous). Enterprise Plus adds managed switchover and a write endpoint, at
about four times the extra price.

### Single sign-on

LiteLLM's own single sign-on is free for up to five users and an Enterprise feature beyond. Without it: Cloud Run IAM
already decides who reaches the admin service; Identity-Aware Proxy can put your identity provider in front of it; or a
small portal of your own can call LiteLLM's admin API for self-service. Teams do not need the UI: they change files.

### Without LiteLLM's paid parts

Safety rules per team, a record of admin changes, your own keys, keeping words, MCP and agents (all from 1.1.0) are built
without LiteLLM's paid parts.

## What it costs

List prices in GBP, November 2026, London and Belgium, 730 hours, before tokens:

| | Trial | Production |
|---|---|---|
| Two gateways (1 vCPU, 4 GiB, always on) | 113 | 113 |
| Cloud SQL | 25 | 184 |
| Redis, two regions (1 GB; with replicas in production) | 57 | 97 |
| Load balancer, two regions | 58 | 58 |
| Private endpoints, admin service, logs, secrets, DNS (estimate) | 25 | 30 |
| **A month** | **about 280** | **about 480** |

Tokens are usually the larger part: 100,000 calls of 1,000 tokens in and 300 out on Gemini 3.5 Flash in `eu` are about
350. Model Armor's first 2 million tokens a month are free, then about 0.08 per million.

## Security

- **No internet route.** No NAT; Google is reached through Private Google Access, and private endpoints for the `eu`
  location and Model Armor. A compromised dependency has nowhere to send anything.
- **Predict only.** The gateway's identity can call models in team projects and do nothing else there. It can do so in
  every team's project: protect it, and keep the filter.
- **Keys are never in Terraform state or plans**: made by LiteLLM (`key_maker: litellm`) or in memory, written only to
  secrets by the key step; the database's password is sent with a write-only argument and never kept. Redis's password, and
  the trial CA's private key, are in the state; its bucket is private and versioned.
- **The image** is verified (cosign, keyless), pinned by digest, runs as a non-root user, and holds only LiteLLM's open
  source parts.
- **The salt key must never change**: it encrypts what LiteLLM keeps in the database.
- **Apps that could go round** must not hold `aiplatform` roles in their projects; `vpc_sc` puts a VPC Service Controls
  perimeter round every project (measured: enforced, every check passed).
- **Model Armor lowers the risk of a trick; it does not remove it.** Give apps and their tools only what they need.
- **GitHub Actions** can deploy to all these projects. Its identity is accepted only from one repository's `gateway`
  environment (protect it with reviewers), or, on a plan without environments, only from `main`.

Report a fault privately through GitHub's security advisories.

**1.0.0 was rebuilt on 22 November 2026**, hours after it first appeared. In the first build (gateway image
`sha256:844ee672ac10...`) Model Armor read only the last block of user messages: system messages, earlier turns, tool
results and embeddings input were not read, and neither was a model's reasoning. A check that was skipped, as for a very
long text, counted as a pass, and a provider's tools were let through. We found this ourselves. If you pulled 1.0.0 that
day, pull it again, and compare the digest.

