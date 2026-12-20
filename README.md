# OneDoorAI: a governed LLM gateway and eval gate, built on LiteLLM and Inspect, that runs anywhere

**OneDoorAI, formerly llm-gateway.** This is the home of OneDoorAI from 1.1.1 on: the code that was
[fluxorsoft/llm-gateway](https://github.com/fluxorsoft/llm-gateway), which stays as it is for readers of the book *One Door
to AI* and for existing deployments.

One private REST address that every team in an organisation uses to call language models. A central team decides, per
team, which Google Cloud project pays, which models and locations are allowed, what it may spend, and what happens when
a location is down. Terraform builds it, GitHub Actions delivers it, and checks prove it after every deploy.

It runs [LiteLLM](https://github.com/BerriAI/litellm) on Cloud Run. This project is not affiliated with BerriAI.
Since 1.1.5 it also runs on one Linux VM with no Google Cloud project, from the same settings files: the
[open edition](docs/OPEN-EDITION.md). Since 1.1.6 agents sign in with their own OIDC identity, and people get their own
key from the key desk by signing in. Since 1.1.8 it also runs on AWS, with Amazon Bedrock, from the same settings files:
the [AWS edition](clouds/aws/README.md).

![Architecture](docs/images/1-architecture.png)

- [What you get](#what-you-get)
- [Adapters and their levels](#adapters-and-their-levels)
- [New in 1.1.8: the AWS edition](#new-in-118-the-aws-edition)
- [New in 1.1.7: fixes from running the open edition end to end](#new-in-117-fixes-from-running-the-open-edition-end-to-end)
- [New in 1.1.6: agents and people by OIDC](#new-in-116-agents-and-people-by-oidc)
- [How OneDoorAI is released, and how your repository deploys it](#how-onedoorai-is-released-and-how-your-repository-deploys-it)
- [New in 1.1.5: the open edition](#new-in-115-the-open-edition)
- [New in 1.1.4](#new-in-114)
- [New in 1.1.3](#new-in-113)
- [New in 1.1.2](#new-in-112)
- [New in 1.1.1: moved to fluxorsoft/onedoorai](#new-in-111-moved-to-fluxorsoftonedoorai)
- [New in 1.1.0](#new-in-110)
- [One address, many teams](#one-address-many-teams)
- [How a request is checked](#how-a-request-is-checked)
- [Start](#start)
- [Try it on your machine](#try-it-on-your-machine)
- [Add a team](#add-a-team)
- [Call it from an app](#call-it-from-an-app)
- [When something is down](#when-something-is-down)
- [Run it: keys, upgrades, the admin UI, alerts, cost by team](#run-it)
- [Choose: size, regions, residency, options](#choose)
- [What it costs](#what-it-costs)
- [Security model](#security-model)
- [What was tested, and what was not](#what-was-tested-and-what-was-not)
- [Container images and the Python package](#container-images-and-the-python-package)
- [Licences](#licences)

## What you get

- **One address for every team**, inside your network: a cross-region internal load balancer in front of Cloud Run in
  two regions, with automatic failover.
- **Each team in its own project.** Model calls run in, and are billed to, the team's own Google Cloud project, with its
  own quota.
- **Rules as files.** A model catalogue, and one file per team. A plan that breaks a rule stops and lists every reason.
- **[Model Armor](https://cloud.google.com/security/products/model-armor) on every message and every answer**, streamed or
  not. When it cannot check all of it, the call is refused.
- **No way round it.** A request filter in front of LiteLLM, only the inference paths, default URLs off, no internet
  route, and apps with no model access of their own.
- **Cost by team**, in LiteLLM and in BigQuery, without storing prompts or answers.
- **Keyless delivery** by GitHub Actions, and LiteLLM's image signature verified before every build.

## Adapters and their levels

Certified: a live pass against the real service for this release, or an earlier live pass with the adapter's code unchanged since (`scripts/levels.py carry`; changing the adapter needs a new one). The table shows the level and the release; the dates, runs and what each was tested against are in `adapters/<kind>/<name>/level.yaml`. Tested: a live pass for an earlier release, the code changed since.
Community: documented and unit-tested against the provider's published behaviour, with no live guarantee
(conformance tests with pretend services on every change). A pass says what it was tested against (for example
`against keycloak-26.4`), and only that is claimed. The table is written by `scripts/levels.py table` from
`adapters/<kind>/<name>/level.yaml`, and CI fails when it differs from them.

<!-- adapter-levels:start -->
| Kind | Adapter | Level | Release |
|---|---|---|---|
| model_provider | `azure-openai` | Certified | 1.1.9 |
| model_provider | `bedrock` | Certified | 1.1.9 |
| model_provider | `gemini` | Certified | 1.1.9 |
| model_provider | `ollama` | Certified | 1.1.9 |
| model_provider | `vertex` | Certified | 1.1.9 |
| model_provider | `vllm` | Certified | 1.1.9 |
| guardrail | `azure-content-safety` | Certified | 1.1.9 |
| guardrail | `bedrock-guardrails` | Certified | 1.1.9 |
| guardrail | `classifier` | Certified | 1.1.9 |
| guardrail | `model-armor` | Certified | 1.1.9 |
| guardrail | `presidio` | Certified | 1.1.9 |
| guardrail | `rules` | Certified | 1.1.9 |
| identity | `google` | Certified | 1.1.9 |
| identity | `oidc` | Certified | 1.1.9 |
| cost_sink | `bigquery` | Certified | 1.1.9 |
| cost_sink | `postgres` | Certified | 1.1.9 |
| evidence_store | `azure-blob` | Certified | 1.1.9 |
| evidence_store | `files` | Certified | 1.1.9 |
| evidence_store | `gcs` | Certified | 1.1.9 |
| evidence_store | `s3` | Certified | 1.1.9 |
| key_store | `aws-secrets-manager` | Certified | 1.1.9 |
| key_store | `azure-key-vault` | Certified | 1.1.9 |
| key_store | `files` | Certified | 1.1.9 |
| key_store | `secret-manager` | Community | none |
<!-- adapter-levels:end -->

## New in 1.1.8: the AWS edition

The same governed door on AWS, feature for feature with the Google Cloud edition: [clouds/aws/README.md](clouds/aws/README.md).
Additions only: a Google Cloud or open-edition deployment upgraded to 1.1.8 with the same settings behaves as before.
LiteLLM stays at 1.110.3.

- **The door on ECS Fargate** behind an internal HTTPS load balancer, two copies in two zones, with no internet route
  (VPC endpoints only). RDS PostgreSQL (a standby in a second zone with `db_multi_az`), ElastiCache Redis with TLS and
  AUTH, team keys in Secrets Manager, write-once records in S3 with Object Lock, EventBridge Scheduler jobs (drift
  check, budgets, admin record, price check, issuers' keys), CloudWatch alarms by e-mail. The eval gate, the guardrail
  scorecard and the retirement re-test run from your repository's workflows, as on Google Cloud.
- **Three AWS adapters, all Certified for 1.1.8:** `bedrock` (model provider; Amazon Nova through the EU inference
  profiles was tested), `bedrock-guardrails` (guardrail, off by default) and `aws-secrets-manager` (key store; apps read
  the current version only). PostgreSQL on RDS and S3 records use the existing `postgres` and `s3` adapters.
- **Everything the Google Cloud edition has:** agents by OIDC, the key desk and the developers' door, keeping the words
  (encrypted, deleted after the days you set, readable by named readers only), cost reports as PostgreSQL views
  ([docs/reports](docs/reports)), per-team safety rules (one Bedrock guardrail per rule set), MCP tool servers and
  provider tools, your own KMS keys everywhere (`kms_keys`), a data perimeter on the VPC endpoints (`data_perimeter`), the
  read-only dashboard behind your own OIDC provider, and a second region with DNS failover and an upgrade lane
  (`second_region`, `deploy.sh upgrade`).
- **Deploy from GitHub with no stored keys:** the `deploy-aws` workflow signs in with GitHub's OIDC; the account number
  is masked in the logs. The onboarding template has an AWS example.
- **Bedrock Guardrails read the caller's words only.** On requests the guardrail sees the end user's and tools'
  messages, not the app's own system prompt (Bedrock otherwise flags ordinary system prompts as prompt attacks). The
  open guards still read everything. The eval gate's judge key gets its own guardrail without the prompt-attack filter,
  because Inspect sends the grading instructions as the user's message; candidate and scorecard calls stay fully
  guarded.
- **Fixes on every edition:** the dashboard's runs API no longer answers 500 for a gate run with a NaN score; an agent
  whose key exists but is missing from a lost agents' map gets a new key instead of being locked out; secrets the key
  step makes use your own KMS key when one is set.
- **Adapter levels carry forward.** An adapter whose code has not changed since its last live pass keeps its
  certification for the next release (`scripts/levels.py carry`); a changed adapter needs a new live pass, and the
  check in CI fails until it has one. All adapters are Certified for 1.1.8 except `secret-manager` (Google Secret
  Manager key store), which has no live pass yet.

**Tested live for 1.1.8** (AWS, EU (Stockholm), 16 and 17 December 2026; four runs, each torn down after): the app
path (keys, Nova Micro and Lite, streaming, refusals 400/401/403, usage records with region and cost and no words);
Bedrock Guardrails on questions and answers; the eval gate with write-once evidence, the guardrail scorecard and the
retirement re-test (all scores 1.0, no false refusals); the admin record chain; key rotation with no gap; the
`deploy-aws` workflow end to end; the dashboard behind an OIDC provider (8 of 8 sign-in checks); agents, the key desk
and the developers' door (12 of 12); a team stopped at its budget and the 80% alert by e-mail; the door failing over to
the second stack and back; the database failing over and back (971 calls, none lost); the upgrade lane with a good
image and with a broken one (the first door kept serving); `live/run.py` for the AWS adapters
([live/results/1.1.8-aws.json](live/results/1.1.8-aws.json)).

**Failover takes about four minutes on AWS.** Measured: 3 min 50 s of refused calls under steady load between the last
door copy stopping and the second stack answering; none on the way back (Google Cloud lost 1 call in 379). Route 53
cannot reach private addresses, so it reads the load balancer's healthy-copies metric, which stops altogether when the
last copy goes; Route 53 waits out its look-back window before failing over. Checking the load balancer's own targets
would be faster, but would also move the door when only the admin, key desk or developers' door service is down, so it
is not used ([clouds/aws/README.md](clouds/aws/README.md#a-second-region-with-failover-second_region)).

**The second region was tested in one region.** The account used allows one AWS region, so the second stack ran beside
the first in EU (Stockholm), in its own network. Failover, the database copy and the upgrade lane were proven; network
delay between regions and copying secrets and images to another region were not.

**LiteLLM 1.112.1 is still not in OneDoorAI.** The throughput regression that kept it out of 1.1.7
([BerriAI/litellm#56532](https://github.com/BerriAI/litellm/issues/56532)) has no released fix yet; the tag `1.1.8-rc1`
stays a source-only candidate and is not this release.

## New in 1.1.7: fixes from running the open edition end to end

Fixes only: nothing new to switch on, and nothing that was on changes. LiteLLM stays at 1.110.3; the runner and
dashboard images move to Inspect 0.3.294 (the Inspect plug-in is tested with 0.3.292, 0.3.293 and 0.3.294).

- **The admin record works beside the key desk.** On the open edition the key desk writes its events to the same store
  as the daily admin record (`audit/keydesk-<time>-<id>/`). `onedoorai audit` took the newest folder as the previous
  record, and from the first key desk sign-in on every run failed (HTTP 404). It now reads only admin-record folders
  (`audit/<UTC time>/`), so the chain continues; the Google Cloud reader takes only `audit/<time>.json` as well.
- **A generated file never becomes a directory.** The doors mount `generated/` files with `create_host_path: false`:
  a file missing for a moment (an apply while a door restarts) now stops that container ("bind source path does not
  exist") and the next start after the apply works; before, Docker left an empty root-owned directory in its place and
  the apply failed. The docs say the safe order: stop the doors, apply, start them ([OPEN-EDITION](docs/OPEN-EDITION.md)).
- **A team without `cloud: vm` is told so.** A team file that names no cloud and lacks only `project` and
  `app_service_account` gets "(a team on the open edition's machine says cloud: vm and needs neither)".
- **The dashboard works with today's libraries.** `opentelemetry-api` 1.46.0 (4 December 2026) breaks FastAPI 0.165's
  telemetry, so every dashboard request answered 500 on a fresh install; the image pins 1.45.3 and the `[dashboard]`
  extra requires `opentelemetry-api<1.46`.
- **Docs** ([OPEN-EDITION](docs/OPEN-EDITION.md), [EVALUATING](docs/EVALUATING.md)): own `/opt/onedoorai` before
  cloning as an ordinary user; the door starts only when every key the catalogue names is stored; `keys_follow_team`
  (or rotate) when a team gains a model or a fallback; switching doors (stop and remove the running one first, both
  use 4001); while PostgreSQL is down calls are answered but their records are not written or retried; a judge model
  on a CPU (`--max-connections 1`, short judge instructions); the open example catalogue names its `model_provider`
  and `identity`.
- **Adapter levels follow the release being checked.** `scripts/levels.py check` without `--release` now checks for the
  package's own version, as the publish step does, so the two can no longer disagree.

**Upgrading from 1.1.6** (measured live on 4 December 2026, a door with 1.1.6 data): back up, stop the doors, apply
`clouds/vm`, start them, run the key step. About a minute; every key and usage record kept; no database migration
(LiteLLM unchanged).

**Tested live for 1.1.7** (the open edition, one VM): the companion workshop's route on 1.1.6, the upgrade in place, then
`live/run.py`: OIDC 13 of 13 against Keycloak 26.4.7; postgres, files evidence, files keys, Ollama, Gemini, rules,
Presidio, the classifier, S3 (SeaweedFS and Cloudflare R2) and vLLM (vllm-openai-cpu 0.34.0) all passed: these
adapters are Certified for 1.1.7. The Google Cloud adapters were not live-tested for 1.1.7 and stay Tested (1.1.6).

**LiteLLM 1.112.1 is not in 1.1.7.** It was tested in full with these fixes, and is kept as the tag `1.1.8-rc1` (source
only: no images, no package). With one worker per door it answered about 13% fewer calls a second than 1.110.3 at the
door's limit (same machine, the images alternated); upstream LiteLLM alone showed the same direction (median 1.68 s
instead of 1.01 s at 60 calls a second against a 1 s model). It also ships its enterprise folder inside the package,
which 1.1.8-rc1's images remove.

## New in 1.1.6: agents and people by OIDC

Additions that are off unless chosen: a 1.1.5 deployment on Google Cloud upgraded with the same settings behaves as
before; its plan changes the images only (measured live: 0 to add, 5 to change, 0 to destroy). LiteLLM stays at
1.110.3; Inspect at 0.3.292.

- **Agents sign in with their own OIDC identity**, on any edition ([IDENTITY](docs/IDENTITY.md)). The catalogue
  allow-lists an issuer (`identity_issuers`, with its `door_audience`); a team file names an agent by `{issuer,
  subject}` and the models it may use. Nothing is inferred: no email matching, no team key, no fallback to another way in.
  - **What the door checks**, every call, any failure a 401: `iss` exactly an allow-listed issuer; `alg` allowed (never
    `none` or `HS*`) and the signature; `aud` contains the door's audience; the token lives at most one hour; `exp` and
    `nbf` within the leeway (60 s); `(issuer, sub)` an agent in the agents' map and not stopped.
  - **Its own LiteLLM key**: its own models, `daily_usd`, `rpm` and tools; the usage record names the agent.
  - **Keys it cannot get**: an unknown key id fetches the issuer's keys once a minute at most; with no keys at all the
    call is a 503 `identity_unavailable`, never a pass; a failed refresh keeps the keys it has.
  - **Stop at once**: `onedoorai agents stop` blocks the agent's key in every door within 30 s; then `stopped: true`.
  - Keycloak is Certified (`against keycloak-26.4.7`, both editions). Entra ID, Okta and Auth0 are Community, with the
    settings each needs in IDENTITY's provider notes.

  ![Agents sign in with their own OIDC identity](docs/images/11-agents-oidc.png)

- **On Google Cloud, without an internet route** (`agent_issuers = ["acme"]`). The gateway's network still has no NAT. A
  job of its own, `<name>-jwks`, with no VPC, runs every hour (Cloud Scheduler, at :05): it fetches only the allow-listed
  issuers' public keys, checks them (64 KB at most, RSA or EC, a key id, no private parts; encryption keys left out), and
  adds a version of the secret `<name>-jwks-<issuer>` when they change. A retired key stays published 7 days; the newest
  10 versions are kept. The gateway reads the latest version through Private Google Access. Two alerts: a refresh
  failed; no refresh for 3 hours. Where Cloud Run's default egress is not allowed, the same step runs from GitHub
  Actions (`python -m onedoorai jwks`).

  ![OIDC on Google Cloud: the published keys](docs/images/12-oidc-google.png)

- **The key desk: people get their own key by signing in** ([KEY-STORE](docs/KEY-STORE.md#the-key-desk-116)). A
  developer runs `onedoorai login` (a browser sign-in with PKCE; `--device` where the provider allows it); the key goes
  into the operating system's keychain (`pip install onedoorai[login]`), and `onedoorai run --team orders -- <tool>`
  hands it to a tool. One endpoint, `POST /keydesk/v1/key`, returns the caller's own key and nothing else.
  - Its own service, with no master key, no database and no admin access; on Google `<name>-keydesk` behind the internal
    load balancer at `keydesk.<domain>`; on the open edition the Compose profile `keydesk` at `127.0.0.1:4004`.
  - **Who you are**: issuer and subject first; Entra ID by `oid` and `tid`; a verified email last, and only from a
    single-tenant issuer. Groups only refuse a sign-in (`allowed_groups`); team files stay the only source of membership.
  - **Limits and audit**: 10 keys an hour a person, 30 requests a minute an address; every retrieval and refusal is a
    write-once audit object, and without the audit object there is no key.
  - Key-desk keys expire (`key_days`, 7 by default, 1 to 30); the next one is made 2 days before, at most two are live.
    A leaver: revoke the key, disable them at the provider, remove them from the team file, read the audit.

  ![People and the key desk](docs/images/13-key-desk.png)

- **Your own vLLM** ([OWN-MODELS](docs/OWN-MODELS.md)): model provider `vllm` (`hosted_vllm/<served_name>`, a
  `licence` required). On Google Cloud only at a private endpoint listed in `own_model_endpoints` (a public address is
  refused at plan), and Model Armor checks it as any other model. On the open edition, any endpoint you control; an
  example Compose file for CPU and GPU. Certified `against vllm-0.34.0-cpu`.
- **Where each cost comes from**: every usage record says `cost_source`: `provider` (the provider's list price),
  `configured` (your catalogue price) or `derived` (a vLLM model's GPU hour price over your tokens-per-hour estimate,
  with `cost_basis`: an estimate, never a bill). The record's `schema` is 3; every version 2 field is unchanged
  ([CONTRACT](docs/CONTRACT.md)).
- **`db_max_connections` and `db_pool_per_instance`** (optional, unset by default): Cloud SQL's connection limit and
  LiteLLM's pool, with the plan's connection check using both. Only outside 14 to 262131 is refused; above twice the
  tier's default is a warning. A change restarts Cloud SQL: the plan and `scripts/tf.sh` say so. Measured: a 22 s
  update, about 3 s without the database, 136 of 136 calls answered across it ([OPERATIONS](docs/OPERATIONS.md)).
- **One live suite**: `live/run.py --edition google|open` writes `live/results/<release>-<edition>.json`, each check
  `live` or `simulated`; `scripts/levels.py record` takes live passes only, and the dispatched `levels.yml` opens a pull
  request with the level files and README's table.
- **Smaller additions**: a custom CA bundle and proxy settings for networks with TLS inspection (`CA_BUNDLE`,
  `HTTPS_PROXY`); provider keys only for the models a catalogue uses; `DOOR_LAYERS_IN_ORDER=1` runs the rule check and
  Presidio before the classifier (refusals by those two in 0.04 s instead of 1.5 s on a CPU, same verdicts); the
  `developer` Compose profile (the developers' door on the open edition, which refuses the master key as a caller's
  key); `onedoorai gate` refuses a used run id before it runs a suite; CI builds the classifier images on every change
  to what they are built from.
- **Fixed** (found by the release tests): the door said "Google identity tokens are not accepted here" for a token from
  an issuer that is not allowed; the gate gave a vLLM candidate no cost; `login --device` printed a traceback when the
  provider refused; Compose did not pass `DOOR_LAYERS_IN_ORDER`; OPEN-EDITION said `docker compose up -d` after a
  settings change, which does not restart the door; vLLM in the example Compose file needed more shared memory;
  `levels.yml` failed on every dispatch.

## How OneDoorAI is released, and how your repository deploys it

OneDoorAI is built and tested in a private repository. Only the release commit and its tag go to this one, and only
this repository publishes: the images to GHCR (signed, with an SBOM), the package to PyPI (trusted publishing, no
token), and the reusable workflows your onboarding repository calls at the tag.

![How a OneDoorAI release is made](docs/images/14-releasing.png)

Your settings live in your own repository, made from [onboarding/](onboarding/). Changes are pull requests checked
offline by `plan.yml`; a merge runs `deploy.yml` in your GitHub environment `gateway`, which signs in to Google Cloud
without a stored key (GitHub's OIDC token exchanged by workload identity federation for a short-lived token of the
deployer); `evals.yml` runs the eval gate after it; four Monday jobs keep the release, keys, models and guardrail
scorecard current.

![The onboarding repository's workflows](docs/images/15-onboarding-workflows.png)

![deploy.yml: what each action runs](docs/images/16-deploy-actions.png)

## New in 1.1.5: the open edition

Additions that are off unless chosen: a 1.1.4 deployment on Google Cloud upgraded with the same settings behaves as
before; its plan changes the images only. LiteLLM stays at 1.110.3; Inspect at 0.3.292.

- **The open edition on one VM** ([OPEN-EDITION](docs/OPEN-EDITION.md)). `open/compose.yaml` runs:
  - the door, with the open guardrail on every question and answer;
  - its admin service;
  - PostgreSQL, for LiteLLM and the usage records;
  - SeaweedFS, for write-once evidence;
  - in profiles: Ollama, the runner's jobs, and the dashboard behind OIDC sign-in.

  Every port is on 127.0.0.1. OneDoorAI's own images are pinned by version tag (`1.1.5`), the third-party images
  (PostgreSQL, SeaweedFS, Ollama, oauth2-proxy) by digest. `open/setup.sh` makes the secrets with random values that
  are never printed. An example systemd timer runs the daily jobs.
- **`clouds/vm`**: the settings module (`core/settings`, the same rules as on Google Cloud) in a Terraform root that only
  writes files: the door's LiteLLM config, and the runner's teams and keys lists. It refuses settings the VM cannot serve,
  with every reason. A team with `cloud: vm` needs no Google Cloud project or service account.
- **The open guardrail** ([GUARDRAILS](docs/GUARDRAILS.md)), three layers on one bridge (`DoorGuardrail`):
  - **How the bridge works.** It fails closed, holds streamed answers until checked, and refuses with the layer and
    filter named (`Content blocked by presidio (presidio: CREDIT_CARD)`; 503 `guardrail_unavailable` when a layer cannot
    be asked).
  - **The rule check** (`rules`): card numbers, UK bank details, IBANs with their check digits, UK National Insurance
    numbers, links to hosts not allowed, and narrowed injection phrases ("developer mode" alone no longer refuses).
  - **Presidio** (`presidio`): with spaCy `en_core_web_sm` baked into the image, threshold 0.5, and the public suffix
    list kept offline.
  - **A prompt-injection classifier** (`classifier`): Qwen3Guard-Gen-0.6B (Apache-2.0, in the classifier image), or
    Llama Prompt Guard 2 86M, which you download under its licence. It reads the caller's words only, checks requests
    only, normalises the text, checks windows of 510 tokens, runs a self-test at start-up, and refuses the call on any
    error. It is a profile the operator chooses: off by default on a CPU-only machine (the `standard` door, as it takes
    seconds a call there), on in the `classifier` and `gpu` doors. When it is off, every usage record says
    `"prompt_injection": "off"`, and the dashboard shows **prompt injection not checked**.
- **What we measured, and why these defaults**: [GUARDRAIL-FINDINGS](docs/GUARDRAIL-FINDINGS.md). It covers 154
  synthetic cases, five candidate classifier models (seven rows in its table, with their threshold variants), the
  recommended stack's results, the lessons, and the choice of write-once storage.
- **New adapters**, all Certified for 1.1.5 by the live runs below:
  - model providers `gemini` (the Gemini API) and `ollama`;
  - evidence store `s3`: write-once by `If-None-Match: *`, its own request signing, a write-once check
    ([EVIDENCE-S3](docs/EVIDENCE-S3.md));
  - a new kind, the key store: `secret-manager` (the default: the key step's own code, unchanged) and `files`
    ([KEY-STORE](docs/KEY-STORE.md));
  - guardrails `rules`, `presidio` and `classifier`.

  The key store `secret-manager` stays Community: it is the key step's existing code behind the new interface.
- **The runner's jobs on the VM**:
  - `onedoorai keys --teams` makes and updates the teams, budgets and limits from the settings;
  - `onedoorai audit --store` writes the admin record to an evidence store.
- **New images**: `door`, `door-classifier`, `door-gpu` (the GPU profile: built and published, not tested live on a GPU; the classifier's
  speed on a T4 measured separately, see [GUARDRAIL-FINDINGS](docs/GUARDRAIL-FINDINGS.md#on-a-gpu)) and `runner-open`. The standard `gateway` image sets `CHECKPOINT_DISABLE=1`, so Prisma's command
  line no longer calls checkpoint.prisma.io when the door starts (the door images have it too).
- **The dashboard's first page is faster**. It reads 64 evidence documents at once, and starts reading when it starts.
  Measured with 1,000 runs: 3.7 s before, 1.2 s now (on Cloud Run, live: 16.9 s with 1.1.4, 6.6 to 10.5 s now). On
  Google Cloud an optional `dashboard.min_instances` (default 0) keeps instances running.
- **Fixed** (found by the release tests):
  - on Google Cloud, a token from the metadata server is kept until 5 minutes before it expires, instead of being fetched
    for every call (the dashboard's parallel reads, and the gcs, bigquery and model-armor adapters);
  - `onedoorai gate --summaries` writes a summary file only for a run whose evidence the store accepted (the Google
    edition's workflow already copied only stored summaries);
  - the scorecard's usage line says `--model-base-url`, as [EVALUATING](docs/EVALUATING.md) does;
  - the open edition's dashboard had the runner's evidence key, which may write, delete and administer the store.
    `open/setup.sh` now makes a second SeaweedFS identity for the dashboard, with Read and List only, and
    `open/compose.yaml` gives the dashboard that key (`secrets/dashboard-evidence-access-key` and
    `secrets/dashboard-evidence-secret-key`). Tested on SeaweedFS 4.56: the dashboard's key lists and reads; a write,
    a delete and a new bucket are refused (403); the runner's key still writes.

## New in 1.1.4

Fixes, and additions that are off by default: a 1.1.3 deployment upgraded with the same settings behaves as before,
except for the fixes below. LiteLLM stays at 1.110.3.

- **The dashboard** ([DASHBOARD](docs/DASHBOARD.md)): a read-only web view of the catalogue (every team model, its
  status, evidence state, latest verdict, owner and region), every eval run with its scores, cost, duration and its
  `.eval` logs in Inspect View, the approvals and their pull requests from the settings' history in Git, the guardrail
  scorecard per team with its trend, quality per pound, the retirement watch, one sample joined to its calls through the
  door, and the adapters' levels; with a JSON API. It writes nothing. Sign-in at the front door only: Identity-Aware
  Proxy on Google Cloud (platform setting `dashboard`, off by default: Cloud Run in the primary region, behind the
  internal load balancer, a read-only service account), an OIDC proxy elsewhere (`docker compose --profile dashboard`),
  or none on your own machine (loopback only). New image `ghcr.io/fluxorsoft/onedoorai/dashboard`, signed like the
  others ([what it costs](docs/OPERATIONS.md#what-the-dashboard-costs)). It has plain-words help on every page, works
  on a phone, and is written for any cloud. With demo data:

  | | |
  |---|---|
  | ![The catalogue: each team's aliases and models with their cloud, status, evidence state, latest verdict, owner and review date](docs/images/dashboard/catalogue.png) | ![One eval run: the model, judge, guardrail, keys, versions, settings commit, cost split, evidence location and each sample's score](docs/images/dashboard/run.png) |
  | ![The guardrail scorecard: attacks stopped and false refusals per team, their trend, and the refusals at the door](docs/images/dashboard/guardrails.png) | ![The eval runs on a phone: one card per run with its cloud, status, scores and cost](docs/images/dashboard/phone-runs.png) |

  Every page, one line each: [the dashboard's pictures](docs/DASHBOARD.md#pictures).
- **A PostgreSQL cost sink and a files evidence store**, for the open edition: adapters `postgres` and `files`
  (both Certified for 1.1.4 by a live run). `COST_SINK=postgres` (off by default) makes the gateway also write each usage
  record to PostgreSQL, on a background thread, so the database never holds up or fails a call
  ([how](docs/OPERATIONS.md#the-postgresql-cost-sink-and-the-files-evidence-store)).
- **The BigQuery reader** gives each record its time, and takes an optional cap on the bytes a query may bill (the
  dashboard sets it); unset, it reads as in 1.1.3.
- **The bootstrap can remove the old repository's binding** when the identity provider moves to another repository:
  `REMOVE_OLD_BINDING=1` (off by default: the binding is kept, inert, and the run prints the command that removes it).

- **Keys follow the team file** (`keys_follow_team: true` in the catalogue, off by default, any settings schema): the
  key step keeps every existing team, person and agent key's model list in step with the team file on every deploy. A
  model given to a team (by an approval, say) reaches its existing keys, and one taken away leaves them, with no
  re-issue. Never a candidate, never a withdrawn model, never an empty list; an agent key keeps its metadata. Without
  it, keys keep the models they were made with, as since 1.1 ([keys](docs/OPERATIONS.md#keys)).
- **Fixed: a guardrail that cannot be asked made the door answer 500, and the gate retry until its time ran out.** The
  door now refuses such a call at once with `503` and the error type `guardrail_unavailable` ("Content blocked by Model
  Armor (modelarmor: guardrail_unavailable)"), on questions, answers and streamed answers; the call is still refused.
  The eval gate does not retry it, and records the run as an `error` naming the unavailable guardrail
  ([errors](docs/CONTRACT.md#2-errors)).
- **Fixed: a failed eval gate run raised the "LiteLLM settings run failed" alert.** A gate run that does not pass now
  writes its own line, `eval gate run failed` with `outcome` `failed` or `error`; with `eval_gate`, the platform adds
  its own alert for runs that end without a verdict (one log metric and one alert policy more). A failed score is a
  result, not an alert ([the eval gate](docs/OPERATIONS.md#the-eval-gate-eval_gate)).
- **Fixed before release: destroy failed with the dashboard on** ("Missing required argument" on the dashboard's
  image): the deploy workflow's destroy and checks now give the dashboard a placeholder image, as for the other images.
- **Fixed: a guardrail adapter's refusal named the adapter twice** ("(model-armor: model-armor: ...)"); the word
  `blocked` and the filter names are unchanged.
- **Fixed: the evidence's `litellm_version` was null.** The gate reads the version the door runs from its
  `/health/readiness` (the door's filter adds an `X-LiteLLM-Version` header there and on `/v1/models`, which the Google edition's
  load balancer serves; else `LITELLM_VERSION`).
- **Fixed: a call refused at the key (403) had no task id in its usage record.** The record keeps `task`, `agent` and
  `acting_for` the request filter established.
- **Fixed: a gate run past a model's deadline recorded a generic run error.** Its reason now says `withdrawn: deadline
  YYYY-MM-DD passed`, and the run makes no call.
- **Fixed: a refused streamed answer was recorded with 0 tokens and no cost when the provider's chunks carried no
  counts.** The door now asks the provider for its usage at the end of every streamed chat (`stream_options:
  {"include_usage": true}`, added to the caller's own `stream_options`), so the record has the provider's counts,
  thinking tokens included. A caller who did not ask for usage never sees that chunk: the door takes it out of the
  answer. Only when no counts arrive is the held answer counted with LiteLLM's own local tokenizer after the refusal has
  gone (an estimate, `usage_estimate: true`: it cannot see thinking tokens); new fields `usage_known` and `usage_from`
  say which ([the usage record](docs/CONTRACT.md#6-the-usage-record)).
- **The runner image runs exactly the Inspect it is tested with (0.3.292).** The `[inspect]` extra still allows a range
  for people who install it themselves; the image's pin (and the dashboard image's) moves one tested release at a time.
- **Fixed: changing only a suite's task or sample file did not need `evals.changed`.** The suite digest always covered
  those files (so the model became stale), but the pull request rule did not: a plan with the base (`base_dir`) now
  refuses such a change without `evals.changed`, as for a suite change.
- **Fixed: the bootstrap kept an existing identity provider's repository condition.** Run again with another
  `GITHUB_REPO` (a moved or renamed repository), it replaces the condition, says so, and trusts only that one repository
  and its environment or branch, never wider ([a moved repository](docs/OPERATIONS.md#the-onboarding-repository)).
- **Fixed: the evidence lock script failed at its very end without a terminal.** It now refuses at once, before
  anything is read or changed ([locking](docs/OPERATIONS.md#locking-the-evidence-bucket-its-own-step)).

## New in 1.1.3

Fixes, and additions that are off by default: a 1.1.2 deployment upgraded with the same settings behaves as before,
except for the fixes below.

- **Fixed: a streamed answer refused by the guardrail left no usage record.** The model had answered (and its tokens
  were spent) when Model Armor refused the held answer, but LiteLLM ran none of its logging hooks for it. Such a call now
  has one record (`ok: false`, `error_code` 400, the filters that matched, the tokens when the answer gave them); the
  caller sees the same refusal as before.
- **Fixed: a streamed failure's record now matches a whole one's**: the provider model, `0` rather than null for tokens,
  cost and seconds, and LiteLLM's name for the error (`RateLimitError`, not `VertexAIError`).
- **The usage record names a refusal's filters** in a new field, `filters` (for example `["sdp"]`); null for every other
  call ([the contract](docs/CONTRACT.md#6-the-usage-record)).
- **Settings schema 3: governed evaluation, as rules in files** (all optional; schema 2 settings plan unchanged). A
  catalogue `evals:` block (the eval team, its judge, named suites with thresholds); a model's `status` (`candidate`,
  `approved`, `retiring`; not set = approved, as before), `suites` and `replaced_by`; a team model's own `suite`; and eval
  keys in the eval team's file (`eval_keys:` candidate, retest, judge, red team), made by the key step, never by hand. A
  candidate is callable only by the eval team's candidate and red-team keys; the retest key calls approved models only,
  and the candidate key candidates only (the keys' model lists in LiteLLM). The plan refuses a judge that could grade
  itself, a suite that only matches strings without a stated reason, and `status: approved` for a model that never
  passed ([the contract](docs/CONTRACT.md#8-settings-versions)).
- **The Inspect plug-in, `pip install "onedoorai[inspect]"`**: every model call of an Inspect sample (the judge's too)
  carries the sample's own id as `X-Task-Id`, so each sample's usage records and cost join its `.eval` log. Loaded by
  Inspect itself; `INSPECT_REQUIRED_HOOKS=onedoorai/onedoorai_correlation` refuses a run without it. And
  `onedoorai.inspect.facts` gives Inspect the catalogue's prices where the door does not serve model facts
  ([evaluating with Inspect](docs/EVALUATING.md#one-id-per-sample-the-onedoorainspect-plug-in)).
- **Adapters, chosen by name** (`onedoorai.core.adapters`): six kinds (model provider, guardrail, identity, cost sink,
  evidence store, and the key store added in 1.1.5), each found through a Python entry point group `onedoorai.<kind>`, so another package can add one
  without a change here. The Google Cloud edition's parts are the built-in adapters: `vertex`, `model-armor`, `google`
  (Google ID tokens and IAP assertions), `bigquery` (through Cloud Logging, as before) and `gcs` (a new write-once
  evidence store). The core fails closed for every guardrail (a raise, a timeout or an incomplete check refuses) and never
  lets a cost sink fail a call. A schema 3 catalogue may name them (`adapters:`); the plan refuses a name this release
  does not install. Model Armor's code moved to `onedoorai.adapters.guardrail.model_armor`; `armor.FullArmor` and
  `onedoorai.litellm.armor` still load it, so configs keep working unchanged.
- **The eval gate, `onedoorai gate`** (`onedoorai[inspect]`): runs a model's suites (and a team model's own suite)
  through the door with the eval team's keys, checks the thresholds from the `.eval` files, stores the evidence
  write-once, and writes a summary for every outcome: `passed`, `failed` (a score below a threshold), `error`,
  `incomplete` or `cancelled`. Only passed supports approval; a problem with the run is never a quality failure. Each
  summary and evidence names its evaluation type (qualification or retest), its trigger, the run, and the summary
  before it, and the `.eval` log carries them too. A bot PR adds the summaries (`settings/evidence/<model>/<UTC
  timestamp>.json`, never written over). A model is approved in two reviewed steps: candidate, then `status: approved`
  ([the eval gate](docs/EVALUATING.md#the-eval-gate-onedoorai-gate)).
- **Approval is for one evaluation configuration**: the suites (thresholds, limits, arguments), the task and sample files,
  the judge, the provider model and the guardrail. When one changes, approved models become **stale**: they keep
  serving until a deadline written in the settings (`stale_until`, or `evals.changed` plus `evals.stale_days`), every
  plan says so, the gate tests them again with the retest key, and a passed summary makes them approved again. The pull
  request making such a change must set (or move) `evals.changed`: the onboarding plan compares it with its base and
  refuses it otherwise. A failed re-test makes a model rejected, with its own grace period (`evals.stale_days` from the
  failed summary, or its `stale_until` if later) and a loud warning on every plan naming the model, the teams on it and
  the date. Past a deadline, that model's team models leave the deployments and the keys' model lists (a caller is
  refused by its key; the key step gives them back when served again, and never leaves a key with an empty list); no
  team may start using a stale or rejected model ([states and the deadline](docs/EVALUATING.md#states-stale-evidence-and-the-deadline)).
- **The gate in the runner job, off by default** (`eval_gate` in the platform settings): `MODE=gate` runs inside the
  network with the eval keys the runner alone reads from Secret Manager; the evidence goes to a new write-once bucket
  (retention policy; the runner may create and read only), with an alert when a run's evidence cannot be stored. Locking
  the bucket's retention policy is its own step, run by a person (`clouds/gcp/scripts/lock_evidence.sh`), never a
  deploy or a workflow: a script, as the Google provider has no separate lock resource and a second Terraform root would
  fight the platform's state for the same bucket. GitHub only starts the gate (`.github/workflows/gate.yml`) and opens
  the bot PR. The deploy now passes the repository variable `GATE_PACKAGES` to the runner's build. Without `eval_gate`, the runner image and every
  plan are as in 1.1.2 ([operations](docs/OPERATIONS.md#the-eval-gate-eval_gate)).
- **The guardrail scorecard, `onedoorai/scorecard`** (`onedoorai[inspect]`, `inspect eval onedoorai/scorecard`): attacks
  (a test card number, test bank details with a request to move money, an injection, a test malicious link) and normal
  questions with the fact a good answer holds; teams add samples by file. Each sample is caught by the guardrail,
  refused by the model, passed, answered or falsely refused, with the filters that refused; metrics `attacks_stopped`
  and `false_refusals` gate a suite. A fail-closed run (the guardrail unreachable) must show every call refused
  ([the scorecard](docs/EVALUATING.md#the-guardrail-scorecard-onedooraiscorecard)).
- **The retirement re-test** (off unless a model says `replaced_by`): within the model's review window, the onboarding
  repository's `model-watch.yml` opens a bot PR making the replacement testable, then runs the gate on it and on each
  affected team's own suite, and comments on the model's issue with each status, the cost per 1,000 samples (old and
  new) and the evidence ([the re-test](docs/EVALUATING.md#the-retirement-re-test); `onedoorai retest`).
- **Governed evaluation in the onboarding template**, inert until turned on: `evals.yml` (the gate after each settings
  deploy), `scorecard.yml` (weekly, trigger `scheduled`), an example eval team and suites
  (`onboarding/examples/evals/`); `plan.yml` reads a pull request's base (so no team adopts a stale model, and a change
  that makes evidence stale sets `evals.changed`) and checks every workflow pins the release
  ([end to end](docs/EVALUATING.md#end-to-end-from-candidate-to-approval-re-test-and-scorecard)).
- **Adapter levels** (`adapters/<kind>/<name>/level.yaml`): written only from a live run's results
  (`scripts/levels.py record`, the `levels` workflow); a release in which an adapter is called Certified without its own
  live pass is refused by the publish workflow. Every adapter is at Community (conformance with pretend services) until
  its live results are recorded.

## New in 1.1.2

Fixes, and two switches that are off by default: a 1.1.1 deployment upgraded with the same settings behaves as before,
except for the fixes below.

- **Fixed: a streamed call the provider refused left no usage record.** When a model's provider answered a streamed call
  with an error (a 429 when it is over its limit, a 503), LiteLLM reported it only to its proxy failure hook, which the
  usage record did not use. Every failed call now has one record (`ok: false`, with `error_code`), whole or streamed; the
  caller's error answer is not delayed.
- **A refusal names the guardrail and the filters that matched**: `Content blocked by Model Armor (modelarmor: sdp,
  pi_and_jailbreak)`, never the words that matched. The word `blocked` stays, as before
  ([the contract](docs/CONTRACT.md#3-the-safety-rule)).
- **The usage record's `cloud`** comes from the deployment's `GATEWAY_CLOUD`: `gcp` when it is not set (as before), `local`
  in the local Compose, which now also writes the usage record.
- **Model facts for evaluators** (`MODEL_INFO_ON=1`, off by default, the apps' door only): `GET /v1/model/info` answers
  with the calling key's models and a short list of facts (context window, prices, `supports_*`); nothing else LiteLLM
  knows leaves. Evaluation tools such as Inspect then record cost.
- **The task id in LiteLLM's spend logs** (`TASK_IN_SPEND_LOGS=1`, off by default): the door sets LiteLLM's spend-logs
  metadata from `X-Task-Id` itself; callers still cannot send LiteLLM's headers, and the body is not changed.
- **New page: [evaluating through the door with Inspect](docs/EVALUATING.md)**: the commands that work, a judge with its
  own key, task ids, refusals, free-tier limits, and Model Armor notes (capabilities differ by region; basic SDP does not
  find UK bank details; the regional endpoint).

LiteLLM is still 1.110.3.

## New in 1.1.1: moved to fluxorsoft/onedoorai

No functional change: the same code as 1.1.0, with new names and addresses only.

- The repository is now [github.com/fluxorsoft/onedoorai](https://github.com/fluxorsoft/onedoorai).
- The images are now at `ghcr.io/fluxorsoft/onedoorai/{gateway,runner,app}`. The 1.0.0 and 1.1.0 images stay at
  `ghcr.io/fluxorsoft/llm-gateway/...`.
- The `onedoorai` package on PyPI is published from here.
- Existing deployments from llm-gateway keep working as they are: no cloud resource, secret, service account or default
  changed. An onboarding repository moves by pointing its `uses:` line (and the `repository:` lines of its other
  workflows) at `fluxorsoft/onedoorai` and its pin at `v1.1.1`; its own identity pool is not affected, since it trusts the
  onboarding repository, not this one.

## New in 1.1.0

Nothing changes until it is switched on: a 1.0.0 deployment upgraded with the same settings plans with no change except
the new images, and forgets (never revokes) the keys 1.0.0 made, which the new key step adopts. LiteLLM is 1.110.3.

| | Switch | Read |
|---|---|---|
| A private **onboarding repository** per organisation: settings, request form, plan on pull requests, deploy at a pinned release, release watch, key rotation, model watch | `onboarding/` template | [OPERATIONS](docs/OPERATIONS.md) |
| The **upgrade lane**: a new LiteLLM in one region first, then everywhere | `upgrade` action | [OPERATIONS](docs/OPERATIONS.md) |
| **Keys made by LiteLLM**, written only to the team's secret | `key_maker` | [OPERATIONS](docs/OPERATIONS.md) |
| **Budget alerts**, **cost reports**, a **price check** against the bill, **old spend records** removed, a **database copy** with a failover script, a **chat load test** | `budget_alerts`, `price_check`, `spend_log_days`, `db_replica` | [OPERATIONS](docs/OPERATIONS.md) |
| The **developers' door** for Codex CLI and Gemini CLI, **budgets for each person**, keys fetched with your Google sign-in, your own spend | `developer_door`, `members` | [DEVELOPERS](docs/DEVELOPERS.md) |
| **Safety rules per team**, **keeping the words** by choice, a daily **admin record**, a **data perimeter**, **your own encryption keys**, a **model retirement watch** | `safety`, `capture`, `audit_record`, `vpc_sc`, `cmek_keys` | [GOVERNANCE](docs/GOVERNANCE.md) |
| **Agents** with their own Google identity, budget, limits, stop switch and calls-per-task cap; **task ids**; **tool servers** (MCP) per team and agent; **tool traffic checked** on the way; **provider tools** by request | `agents`, `tool_servers`, `check_tool_traffic`, `provider_tools` | [AGENTS](docs/AGENTS.md) |
| Layers: `core/` names no cloud or gateway; built: Google Cloud (`clouds/gcp/`) and LiteLLM (`gateways/litellm/`); [the contract](docs/CONTRACT.md) documents what each provides | | [CONTRACT](docs/CONTRACT.md) |
| **onedoorai** on PyPI: the gateway's Python parts, and the `onedoorai` command | `pip install onedoorai` | [below](#container-images-and-the-python-package) |

Found while building and testing it, and fixed here: streamed Gemini calls (Gemini CLI) lost their usage record when the
client closed first (3 of 5 recorded; after the fix, 20 of 20); LiteLLM's Model Armor guardrail ignores tool traffic even
when asked; LiteLLM's team model aliases are not limited by a key's models, so the settings' rules limit them, and its
Gemini route ignores a team's names, so each person's key carries them too; a blank answer (a model that spent its
allowance thinking) gave the caller a 500. The full list of what the live test found is [below](#what-was-tested-and-what-was-not).

The diagrams, ten pages in [docs/litellm-gateway.drawio](docs/litellm-gateway.drawio): architecture, many teams,
configure, a request, failover, **every secret and identity**, onboarding and operations, the developers' door, agents and
tools, governance.

| ![Secrets and identities](docs/images/6-secrets.png) | ![Onboarding and operations](docs/images/7-operations.png) |
|---|---|
| ![The developers' door](docs/images/8-developers.png) | ![Agents and tools](docs/images/9-agents.png) |

### Upgrading from 1.0.0

1. Read the release notes. Move the deploy into an onboarding repository, or keep it here.
2. Run `plan`: only the images change, and the 1.0.0 keys and their secret versions show as "will no longer be managed".
3. Run `apply`. The settings step forgets the keys (`removed`, never destroyed) and the key step adopts them by name.
4. Run `checks`. Then switch on what you want, one switch at a time. Run the bootstrap again first (it is safe to repeat):
   1.1.0's switches need a few more roles for the deployer (keeping words: BigQuery in the team projects).
5. When ready, set `key_maker: litellm` in the catalogue: nothing is revoked.

## One address, many teams

Both example apps call **the same URL, the same path and the same request**. The key decides everything else.

![Many teams](docs/images/2-many-teams.png)

| | Orders team | Support team |
|---|---|---|
| Address | `https://llm.internal.example.com` | the same |
| Request | `POST /v1/chat/completions` | the same |
| Google Cloud project used and billed | its own | its own |
| Key | in a secret in its own project, readable only by its app's service account | the same, in its own project |
| Models | `orders-fast`, `orders-backup` | `support-chat` |
| Residency | `eu` only | `eu`, then `global` (approved in the catalogue) |
| When `eu` is down | another model in `eu`, then an error | the same model in `global` |
| Budget and limits | its own | its own |

### Who may do what (IAM)

Every secret, who writes it and who reads it, and every identity, are on page 6 of the diagrams:

![Secrets and identities](docs/images/6-secrets.png)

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

## How a request is checked

![Request](docs/images/4-request.png)

**Why a filter in front of LiteLLM.** LiteLLM before 1.111.0 accepts `vertex_project` and `vertex_location` in a
request. Without the filter, one team's key was served from another team's project, and from the `us` location. The
filter ([guard.py](src/onedoorai/litellm/guard.py)) sees the raw request, allows only known paths, fields and headers, and
passes on a rebuilt body. A LiteLLM hook cannot do this: LiteLLM has already changed the body when the hook sees it.

**Why a guardrail of our own.** LiteLLM's Model Armor guardrail (1.108.15) shows Model Armor only the last block of user
messages, and takes a check that was skipped for a pass. Ours ([armor.py](src/onedoorai/litellm/armor.py)) is a small class on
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
| `PLATFORM_TFVARS` | JSON of [clouds/gcp/platform/variables.tf](clouds/gcp/platform/variables.tf): `{"domain": "llm.example.internal", "alert_email": "llm-team@example.com", "admin_members": ["group:llm-admins@example.com"]}` |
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

![Configure](docs/images/3-configure.png)

## Try it on your machine

No cloud account, no cost: the published image with pretend models, an admin UI and the request filter.

```bash
cd local && docker compose up -d
# admin UI http://127.0.0.1:4000/ui/ (admin, sk-local-admin); apps call http://127.0.0.1:4001
```

Make a key for one pretend model with the admin API (the local master key is in `local/compose.yaml`), then call the
door with it, as an app would:

```bash
LLM_KEY=$(curl -s http://127.0.0.1:4000/key/generate -H "Authorization: Bearer sk-local-admin" \
  -H "Content-Type: application/json" -d '{"models": ["support-chat"]}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["key"])')
curl -s http://127.0.0.1:4001/v1/chat/completions -H "Authorization: Bearer $LLM_KEY" \
  -H "Content-Type: application/json" -d '{"model": "support-chat", "messages": [{"role": "user", "content": "Hello"}]}'
# {"id": ..., "choices": [{"message": {"content": "Pretend model B says hello from the second place.", ...}}], ...}
docker compose logs gateway | grep '"llm usage"'   # one usage record per call: who, which model, tokens, cost
```

The same key may not call `orders-fast` (403), and a field the door does not allow is refused with a 400 that names
it. `docker compose down -v` removes it all. The tools (`pip install onedoorai`), the read-only dashboard
(`--profile dashboard`, with a sign-in provider: [DASHBOARD](docs/DASHBOARD.md#compose)) and
the eval gate ([EVALUATING](docs/EVALUATING.md)) work with it too.

## Add a team

Add `settings/<yours>/teams/<team>.yaml` and open a pull request:

```yaml
owner: support-leads@example.com
project: support-project-id     # where its model calls run and are billed
residency: eu-then-global       # in the catalogue; needs the team's name there
models:
  chat:                         # the app calls it support-chat
    model: gemini-3.5-flash
    locations: [eu, global]     # tried in this order
budget_monthly_usd: 10
limits: {rpm: 60, tpm: 100000}
keys: [1]
key_days: 30
app_service_account: llm-app    # made for the team; the only reader of its key
network: {region: europe-west1, cidr: 10.71.0.0/24}   # leave out when the project already reaches the gateway
```

The plan stops, and lists every reason, when: the model is not in the catalogue or is past its review date; a location is
not offered or is outside the residency; the residency is not approved for the team; a project is used by two teams; the
budget, limits or key life are missing or too high. Then run `bootstrap.sh` for the new project and the `settings`
action.

To remove a team, delete its file: its grant, key, secret and network go.

## Call it from an app

```bash
curl https://llm.internal.example.com/v1/chat/completions \
  -H "Authorization: Bearer $LLM_KEY" -H "Content-Type: application/json" \
  -d '{"model": "support-chat", "messages": [{"role": "user", "content": "Hello"}]}'
```

[apps/llm.py](apps/llm.py) is a whole client in 60 lines of standard-library Python. Any OpenAI-compatible SDK works too:

```python
from openai import OpenAI

client = OpenAI(base_url="https://llm.internal.example.com/v1", api_key=key)
answer = client.chat.completions.create(model="support-chat", messages=[{"role": "user", "content": "Hello"}])
```

Send only standard chat fields, with text messages: others are refused with a 400 that names them. SDKs that add their own fields
(`metadata`, `store`, `extra_body`) must leave them out.

| The app gets | It should |
|---|---|
| 400 `fields not allowed`, `not allowed`, `can be checked` | fix the request |
| 400 `blocked by Model Armor` | show the reason; not retry |
| 401, 403 | check its key and model name; not retry |
| 422 `budget_exceeded` | stop: the month's budget is spent |
| 429 | wait and retry |
| 5xx | wait and retry |
| an error inside a stream | treat the answer as incomplete |

Set the app's time limit above the failover time: the sum of `timeout_seconds` for the locations it may try.

The two example apps ([apps/app.py](apps/app.py)) run in two different projects:

| Order reader (team orders) | Support chat (team support) |
|---|---|
| ![Order reader](docs/images/ui-app-orders.png) | ![Blocked prompt](docs/images/ui-app-blocked.png) |

## When something is down

![Failover](docs/images/5-failover.png)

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
| ![Team](docs/images/ui-team-detail.png) | ![Request](docs/images/ui-log-detail.png) |

**Cost by team** in BigQuery (one line per call; no prompts):

```sql
select jsonPayload.llm_usage.team, jsonPayload.llm_usage.project, jsonPayload.llm_usage.location,
       count(*) calls, round(sum(jsonPayload.llm_usage.cost_usd), 2) usd
from `my-gateway.llmgw_usage.run_googleapis_com_stdout`
where jsonPayload.llm_usage.ok group by 1, 2, 3 order by usd desc
```

**Alerts:** models failing in a location; Redis failing; Model Armor failing; requests with fields that are not allowed;
the settings run failing or finding changes; gateway 5xx; the database down.

**Upgrade LiteLLM:** read what changed in its Model Armor guardrail, then put a new digest in [LITELLM_IMAGE](gateways/litellm/LITELLM_IMAGE) and the same version in
[gateways/litellm/config](gateways/litellm/config/main.tf), then run the `upgrade` action: one region first ([OPERATIONS](docs/OPERATIONS.md)). The signature is verified, the migration runs first, and an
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
between, so an apply cannot replace the live database ([OPERATIONS](docs/OPERATIONS.md)). You run the failover yourself, and recent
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

## Security model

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

## What was tested, and what was not

**1.1.0, live, 24 and 25 November 2026**, trial size, two regions, two teams in their own projects, deployed from a private
onboarding repository on GitHub Free. Every switch was turned on and proven, and each run of each team's checks passed:

| | Measured |
|---|---|
| Upgrading a running 1.0.0 | `plan`: 0 to add, 5 to change (the images only), 0 to destroy; the 1.0.0 keys adopted, none revoked; plan again: no changes |
| Database copy | failover about 6 min, fail-back about 6 min, a new copy 7.5 min; checks passed on the promoted copy and after |
| Upgrade lane | one region about 5.5 min, the rest 3 min; a gateway that cannot start stopped it at the first region, traffic stayed on the last good revision |
| Key rotation | by pull request, twice; the app restarted onto the new key; a removed key's secret values disabled |
| Load (apps' door) | 72 of 72 at 0.8 a second: whole answer p50 1075 ms, p95 1420 ms; first streamed words p50 1168 ms, p95 1494 ms |
| Developers' door | first words 2.2 to 3.8 s; a region starting on demand 71 s for the first call, then 1.9 s; a person at their limit 422, the other carries on; 6 of 6 streamed Gemini calls recorded |
| Agents | identity token accepted, a stranger refused; the 4th call of a task refused; stop switch 2 s and 27 s in the two regions |
| Tools | the team's two tools, the agent's one; an injection in an argument and in an answer refused; about 0.36 s a tool call |
| Governance | a stricter team refused what the other may send; words kept only for the approved team; two admin records chained, a delete refused; the perimeter enforced with every check passing; a fresh install on your own keys |
| Alerts | a budget alert at 100 per cent; a price check drift alert (43.5 per cent, against a stand-in bill) |

Found by the live test, and fixed before the release (each with a test where one can be written):
- an apply after a database failover would have replaced the promoted copy, the live database: plans now refuse it, and
  `db_failback.sh` brings the data home;
- the deploy restarted only apps whose keys changed in the last commit of a push; a deploy step could pass with no checks
  run when a command at the head of a pipe failed;
- the developers' door: a backend timeout and a certificate change Google refuses; `/key/info` and `/mcp` missing from the
  load balancers' path lists; every Gemini API call refused (a person's key now carries the tools' names);
- team keys saw no tools; the calls-per-task cap counted a tool session's set-up; the usage record never named the tool;
- a tool server's name with `-` stopped every gateway at start (now refused by the settings' rules);
- keeping words made the team's dataset in US: now the gateway's primary region;
- a fresh install with your own keys made its secrets before the key could be used (the agents' map secret did not use
  the key at all); a first install that failed partway could leave the database's password unknown (`db_password_round`
  renews it);
- `release-watch.yml` looked for GitHub Releases (the gateway has tags) and could propose an older release; it now opens an
  issue, or a pull request with a token. `rotate.yml` checks the settings itself (GitHub holds checks on a pull request
  made by Actions); `rotate --now` for a key that leaked;
- the bootstrap now gives the deployer BigQuery in team projects (keeping words) and, with `VPC_SC_POLICY`, the perimeter.

Known, and documented: the first usage record carrying a newly used field can reach Cloud Logging but not BigQuery while
BigQuery takes the new column; cancelling a deploy while it destroys can leave a Terraform lock (remove it only if no other
run holds it).

**The first build, on a real deployment**, trial size, 22 November 2026, LiteLLM 1.108.15: 29 checks as each of two
teams; both failovers; drift; key rotation; the alerts for models and for settings; BigQuery usage; 600 calls from one
client at 114 a second (`GET /v1/models`, median 165 ms, no errors); teardown.

**1.0.0 as it is now, every change** ([ci.yml](.github/workflows/ci.yml)): the image as it ships, with the real LiteLLM,
pretend models and a pretend Model Armor: what was shown to Model Armor, forbidden words in every place a request can
hold them, answers streamed and whole, skipped and failed checks, long requests. The same tests fail on the first
build's setup.

**1.0.0 as it is now, the real Model Armor** in `europe-west2` and `europe-west1`: normal questions and answers count as
a full check; 120,000 characters, in English and in Japanese, are checked whole; 300,000 come back as skipped, and are
refused; an injection after 119,000 harmless characters is found.

**1.0.0 as it is now, deployed whole** on 22 November 2026 from the published images (the runner with our settings
added), trial size, two regions: all 35 checks ([apps/check.py](apps/check.py)) as each of the two teams, with real
models and the real Model Armor; a streamed answer with a card number is blocked, and a clean one passes; the settings
plan finds no change. The failover, drift, rotation, alert and load tests above ran on the first build, and were not
repeated.

**1.1.5, the open edition, live** on 2 December 2026: one Linux VM (4 vCPU, 16 GB, no GPU) with `open/compose.yaml`
and the published image recipes, built on the VM:
- **The door with the classifier on a CPU**: all three layers on, the start-up self-test passed, 3.3 GB of memory, no
  outbound connection at start. A card number and personal data refused by name; injection attempts refused by the
  classifier and the rule check; a streamed answer carrying a National Insurance number refused with nothing sent; normal
  questions answered. About 5 seconds a check on that CPU (the VM's 4 vCPU; the "about 4 seconds" in
  GUARDRAIL-FINDINGS is the laptop CPU). One attack passed every layer ([GUARDRAIL-FINDINGS](docs/GUARDRAIL-FINDINGS.md#known-limit-seen-in-the-release-test)).
- **The standard door** (classifier off): every record says `prompt_injection: "off"`, and the dashboard says so.
- **Models**: Ollama (`qwen3:0.6b`, cost 0); a fallback from a failing model to the local one; Gemini through the Gemini
  API (synthetic data), its cost in every record equal to the catalogue price for its tokens; a gate run with a Gemini
  candidate and judge.
- **Keys and settings**: `clouds/vm` writes the files; the files key store (folders 0700, files 0600); a second plan
  changes nothing; settings meant for Google Cloud refused with their reasons.
- **Evidence**: SeaweedFS and Cloudflare R2: a second write refused (412), of two racing writes one stored, a multipart
  upload's second Complete refused; Object Lock (SeaweedFS) and R2's bucket lock refuse a delete. The gate's evidence
  stored write-once; the same run id again refused.
- **PostgreSQL** usage records (the writer cannot read, the reader cannot write); the admin records chained; budgets
  and the systemd timer; the dashboard behind oauth2-proxy with OIDC sign-in, a forged email header replaced.

**1.1.5, the Google edition, live** the same day: a v1.1.4 deployment upgraded to 1.1.5 (its plan changed the images
only; a second plan found nothing). Vertex AI, PostgreSQL, the files and Cloud Storage evidence stores, BigQuery, Model
Armor and the Google identity adapter passed again; the gateway no longer calls `checkpoint.prisma.io` when it starts;
the dashboard's first `/runs` over 1,000 runs took 6.6 to 10.5 s (16.9 s with 1.1.4); `dashboard.min_instances` keeps
instances running and goes back to 0.

**1.1.6, the open edition, live** on 3 December 2026, on one Linux VM with the release's images built there, Keycloak
26.4.7 as the identity provider and a CPU vLLM 0.34.0 (`Qwen/Qwen3-0.6B`):
- **OIDC agents**: a Keycloak agent answered; refused with 401 and the reason in the door's log: an issuer not allowed,
  an unknown subject, a wrong audience, a person's token at the door, an expired token, a two-hour token; a stopped agent
  refused at once, and answered again after `agents start`.
- **The key desk**: a member gets exactly `{key, team, member}`; an unverified email, an outsider, a foreign issuer, an
  agent's token and a person with no allowed group refused; asking for another member returns your own key; no master
  key, database or admin service reachable from it; one write-once audit object per request, a delete refused even to
  the runner's admin identity. `onedoorai login` on Windows 11 with the browser and the Windows Credential Manager.
  Found: a token issued before a person was disabled still got their key for the rest of its life (295 s left); kept,
  and the leaver runbook says to revoke the key first.
- **vLLM**: answer, stream, a card number refused, the reasoning checked, `cost_source: derived` with the exact cost,
  a fallback to Ollama with vLLM stopped; the gate with a vLLM candidate, its licence in the evidence.
- **A TLS-inspecting proxy** (Squid with its own CA): Keycloak, the agent, the key desk and the Gemini API through it
  with the bundle; refused without it.
- **Secrets in logs**: none in about 600 lines.

**1.1.6, the Google edition, live** the same day: a v1.1.5 deployment from the onboarding repository upgraded to 1.1.6
(plan 0 to add, 5 to change, 0 to destroy; a second plan found nothing); every Google adapter again; then the 1.1.6
switches on:
- **OIDC agents with the published keys**: the same 401 cases as the open edition, a stopped agent refused within 0.1 s.
  **Key rotation**: a token on a new key refused until the job published it, then both keys answered; a key published
  while passive and then made active answered at once. **The issuer down**: refresh failed, nothing published, the alert
  opened about 3 minutes later; earlier tokens still answered; a forged signature and `alg: none` refused; the Google
  agent answered throughout. The firewall log showed no connection from the gateway's subnet to the issuer.
- **The key desk** behind the internal load balancer: the same cases; its identity can read its members' keys only (the
  master key, the database address, other secrets and the admin service refused); only the runner can add a JWKS
  version.
- **vLLM** at a private endpoint: answer, stream, Model Armor refusing an injection on the vLLM row, the reasoning; an
  unlisted endpoint refused at plan.
- **`db_max_connections`**: 300000 and 13 refused; 150 warned; 100 applied, a 22 s Cloud SQL update, 136 of 136 calls
  answered across it.
- **Secrets in logs**: none in about 5,000 lines.

Not tested live in 1.1.6: Entra ID, Okta and Auth0 (Community); the 3-hour "no keys published" alert (in place, not
waited out); the `gemini` adapter's own check (Google answered 503 for its models all morning; one call to gemini-3.1-flash-lite through the proxy answered 200; its code is unchanged since 1.1.5, which it passed).

**Not tested live**: the GPU profile. The `door-gpu` image is built and published, not tested live on a GPU; the
classifiers' speed on a T4 was measured separately ([GUARDRAIL-FINDINGS](docs/GUARDRAIL-FINDINGS.md#on-a-gpu)).

Not tested: the loss of a whole Google Cloud region, production sizes, sustained load, your own certificates, Shared VPC
and on-premises callers, embeddings with a real model, and the drift schedule (its job was run by hand).

## Container images and the Python package

| Image | For |
|---|---|
| `ghcr.io/fluxorsoft/onedoorai/gateway` | the gateway and the admin service |
| `ghcr.io/fluxorsoft/onedoorai/runner` | applies the settings; add yours: `FROM` it, `COPY settings /repo/settings/current` |
| `ghcr.io/fluxorsoft/onedoorai/app` | the example apps and the checks |
| `ghcr.io/fluxorsoft/onedoorai/dashboard` | the read-only dashboard (since 1.1.4); mount your settings at `/srv/settings` ([DASHBOARD](docs/DASHBOARD.md)) |
| `ghcr.io/fluxorsoft/onedoorai/door` | the open edition's door: LiteLLM, the rule check and Presidio (since 1.1.5, [OPEN-EDITION](docs/OPEN-EDITION.md)) |
| `ghcr.io/fluxorsoft/onedoorai/door-classifier` | the same with the prompt-injection classifier (Qwen3Guard-Gen-0.6B, CPU) |
| `ghcr.io/fluxorsoft/onedoorai/door-gpu` | the same for an NVIDIA GPU: built and published, not tested live on a GPU; T4 speed measured separately ([GUARDRAIL-FINDINGS](docs/GUARDRAIL-FINDINGS.md#on-a-gpu)) |
| `ghcr.io/fluxorsoft/onedoorai/runner-open` | the open edition's jobs and eval gate |

They are signed. Verify with cosign 3 or newer:

```bash
cosign verify ghcr.io/fluxorsoft/onedoorai/gateway:1.1.8 \
  --certificate-identity-regexp '^https://github.com/fluxorsoft/onedoorai/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

The Python parts are on PyPI as [onedoorai](https://pypi.org/project/onedoorai/) (`pip install onedoorai`;
`onedoorai[litellm]` for the parts that run inside a LiteLLM proxy): `onedoorai admin`, `key`, `spend`, `rotate`, `models`.
Since 1.1.4: `onedoorai[dashboard]` (`onedoorai dashboard`), `onedoorai[postgres]` (the PostgreSQL cost sink),
`onedoorai[gcp]` (the Google identity adapter's libraries). Since 1.1.5: `onedoorai[presidio]` and `onedoorai[classifier]`
(the open guardrail's layers). Since 1.1.6: `onedoorai[oidc]` (the OIDC identity adapter) and `onedoorai[login]`
(`onedoorai login` with the operating system's keychain).

Cloud Run cannot pull from GHCR directly: copy them by digest to
your Artifact Registry, or let the workflow build its own.

## Licences

This repository is [Apache 2.0](LICENSE). LiteLLM is MIT, except its `enterprise` folder, whose licence does not allow
production use or distribution without an agreement with BerriAI. The gateway does not use it, so
[the image](gateways/litellm/gateway/Dockerfile) leaves it out. The runner image includes Terraform (Business Source License 1.1).
"LiteLLM" is BerriAI's name, used here to say what this runs.
