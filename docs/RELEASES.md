# Releases

What each release added. The current guides are the [README](../README.md) and each edition's own:
[Google Cloud](../clouds/gcp/README.md), [AWS](../clouds/aws/README.md), [Azure](../clouds/azure/README.md),
[open edition](OPEN-EDITION.md).

- [New in 1.1.9: the Azure edition](#new-in-119-the-azure-edition)
- [New in 1.1.8: the AWS edition](#new-in-118-the-aws-edition)
- [New in 1.1.7: fixes from running the open edition end to end](#new-in-117-fixes-from-running-the-open-edition-end-to-end)
- [New in 1.1.6: agents and people by OIDC](#new-in-116-agents-and-people-by-oidc)
- [New in 1.1.5: the open edition](#new-in-115-the-open-edition)
- [New in 1.1.4](#new-in-114)
- [New in 1.1.3](#new-in-113)
- [New in 1.1.2](#new-in-112)
- [New in 1.1.1: moved to fluxorsoft/onedoorai](#new-in-111-moved-to-fluxorsoftonedoorai)
- [New in 1.1.0](#new-in-110)

## New in 1.1.9: the Azure edition

The same governed door on Azure, feature for feature with the Google Cloud, AWS and open editions:
[clouds/azure/README.md](../clouds/azure/README.md). Azure OpenAI (`azure-openai`), Azure AI Content Safety
(`azure-content-safety`), Azure Key Vault (`azure-key-vault`) and Blob Storage (`azure-blob`) adapters; Container Apps
in a private environment, PostgreSQL Flexible Server, a second region with failover, and an edge environment that may
run in another region (`edge_region`). Additions only: a deployment on another cloud upgraded to 1.1.9 with the same
settings behaves as before.

Also in 1.1.9, for every edition:
- **Entra ID tokens.** For an identity issuer with `kind: entra`, the door accepts tokens living up to 90 minutes
  (Entra's access tokens last 60 to 90 minutes by default); every other issuer keeps the one-hour limit.
- **The dashboard's sign-in** names the claim it checks against `email_domains` (`email_claim`; with Entra ID,
  `preferred_username`: users without a mailbox have no `email` claim). The AWS edition gains `allowed_group`.
- **The open edition keeps words** (`capture:`) as the clouds do: a SeaweedFS bucket per team, readable by its named
  readers only, deleted after `capture.days`.
- **Entra ID proven live.** The `oidc` adapter passed live against Entra ID on Azure: agents by client credentials, the
  key desk, the stop switch, and the dashboard's sign-in with multi-factor; Entra ID is no longer Community.
- **Onboarding on Azure**: the template's `deploy.yml` calls `deploy-azure` when `ONEDOORAI_CLOUD` is `azure`, with an
  Azure example in `onboarding/examples/azure`.
- **AWS: the database is always `db.<domain>`.** The name was made only with a second region, so taking a second region
  away left the database secrets on a name that no longer existed. It is now made with one region too. Nothing changes
  for a running install: a one-region install keeps the address its secrets already hold, which still answers.

## New in 1.1.8: the AWS edition

The same governed door on AWS, feature for feature with the Google Cloud edition: [clouds/aws/README.md](../clouds/aws/README.md).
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
  ([docs/reports](reports)), per-team safety rules (one Bedrock guardrail per rule set), MCP tool servers and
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
([live/results/1.1.8-aws.json](../live/results/1.1.8-aws.json)).

**Failover takes about four minutes on AWS.** Measured: 3 min 50 s of refused calls under steady load between the last
door copy stopping and the second stack answering; none on the way back (Google Cloud lost 1 call in 379). Route 53
cannot reach private addresses, so it reads the load balancer's healthy-copies metric, which stops altogether when the
last copy goes; Route 53 waits out its look-back window before failing over. Checking the load balancer's own targets
would be faster, but would also move the door when only the admin, key desk or developers' door service is down, so it
is not used ([clouds/aws/README.md](../clouds/aws/README.md#a-second-region-with-failover-second_region)).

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
  the apply failed. The docs say the safe order: stop the doors, apply, start them ([OPEN-EDITION](OPEN-EDITION.md)).
- **A team without `cloud: vm` is told so.** A team file that names no cloud and lacks only `project` and
  `app_service_account` gets "(a team on the open edition's machine says cloud: vm and needs neither)".
- **The dashboard works with today's libraries.** `opentelemetry-api` 1.46.0 (4 December 2026) breaks FastAPI 0.165's
  telemetry, so every dashboard request answered 500 on a fresh install; the image pins 1.45.3 and the `[dashboard]`
  extra requires `opentelemetry-api<1.46`.
- **Docs** ([OPEN-EDITION](OPEN-EDITION.md), [EVALUATING](EVALUATING.md)): own `/opt/onedoorai` before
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

- **Agents sign in with their own OIDC identity**, on any edition ([IDENTITY](IDENTITY.md)). The catalogue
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

  ![Agents sign in with their own OIDC identity](images/11-agents-oidc.png)

- **On Google Cloud, without an internet route** (`agent_issuers = ["acme"]`). The gateway's network still has no NAT. A
  job of its own, `<name>-jwks`, with no VPC, runs every hour (Cloud Scheduler, at :05): it fetches only the allow-listed
  issuers' public keys, checks them (64 KB at most, RSA or EC, a key id, no private parts; encryption keys left out), and
  adds a version of the secret `<name>-jwks-<issuer>` when they change. A retired key stays published 7 days; the newest
  10 versions are kept. The gateway reads the latest version through Private Google Access. Two alerts: a refresh
  failed; no refresh for 3 hours. Where Cloud Run's default egress is not allowed, the same step runs from GitHub
  Actions (`python -m onedoorai jwks`).

  ![OIDC on Google Cloud: the published keys](images/12-oidc-google.png)

- **The key desk: people get their own key by signing in** ([KEY-STORE](KEY-STORE.md#the-key-desk-116)). A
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

  ![People and the key desk](images/13-key-desk.png)

- **Your own vLLM** ([OWN-MODELS](OWN-MODELS.md)): model provider `vllm` (`hosted_vllm/<served_name>`, a
  `licence` required). On Google Cloud only at a private endpoint listed in `own_model_endpoints` (a public address is
  refused at plan), and Model Armor checks it as any other model. On the open edition, any endpoint you control; an
  example Compose file for CPU and GPU. Certified `against vllm-0.34.0-cpu`.
- **Where each cost comes from**: every usage record says `cost_source`: `provider` (the provider's list price),
  `configured` (your catalogue price) or `derived` (a vLLM model's GPU hour price over your tokens-per-hour estimate,
  with `cost_basis`: an estimate, never a bill). The record's `schema` is 3; every version 2 field is unchanged
  ([CONTRACT](CONTRACT.md)).
- **`db_max_connections` and `db_pool_per_instance`** (optional, unset by default): Cloud SQL's connection limit and
  LiteLLM's pool, with the plan's connection check using both. Only outside 14 to 262131 is refused; above twice the
  tier's default is a warning. A change restarts Cloud SQL: the plan and `scripts/tf.sh` say so. Measured: a 22 s
  update, about 3 s without the database, 136 of 136 calls answered across it ([OPERATIONS](OPERATIONS.md)).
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

## New in 1.1.5: the open edition

Additions that are off unless chosen: a 1.1.4 deployment on Google Cloud upgraded with the same settings behaves as
before; its plan changes the images only. LiteLLM stays at 1.110.3; Inspect at 0.3.292.

- **The open edition on one VM** ([OPEN-EDITION](OPEN-EDITION.md)). `open/compose.yaml` runs:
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
- **The open guardrail** ([GUARDRAILS](GUARDRAILS.md)), three layers on one bridge (`DoorGuardrail`):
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
- **What we measured, and why these defaults**: [GUARDRAIL-FINDINGS](GUARDRAIL-FINDINGS.md). It covers 154
  synthetic cases, five candidate classifier models (seven rows in its table, with their threshold variants), the
  recommended stack's results, the lessons, and the choice of write-once storage.
- **New adapters**, all Certified for 1.1.5 by the live runs below:
  - model providers `gemini` (the Gemini API) and `ollama`;
  - evidence store `s3`: write-once by `If-None-Match: *`, its own request signing, a write-once check
    ([EVIDENCE-S3](EVIDENCE-S3.md));
  - a new kind, the key store: `secret-manager` (the default: the key step's own code, unchanged) and `files`
    ([KEY-STORE](KEY-STORE.md));
  - guardrails `rules`, `presidio` and `classifier`.

  The key store `secret-manager` stays Community: it is the key step's existing code behind the new interface.
- **The runner's jobs on the VM**:
  - `onedoorai keys --teams` makes and updates the teams, budgets and limits from the settings;
  - `onedoorai audit --store` writes the admin record to an evidence store.
- **New images**: `door`, `door-classifier`, `door-gpu` (the GPU profile: built and published, not tested live on a GPU; the classifier's
  speed on a T4 measured separately, see [GUARDRAIL-FINDINGS](GUARDRAIL-FINDINGS.md#on-a-gpu)) and `runner-open`. The standard `gateway` image sets `CHECKPOINT_DISABLE=1`, so Prisma's command
  line no longer calls checkpoint.prisma.io when the door starts (the door images have it too).
- **The dashboard's first page is faster**. It reads 64 evidence documents at once, and starts reading when it starts.
  Measured with 1,000 runs: 3.7 s before, 1.2 s now (on Cloud Run, live: 16.9 s with 1.1.4, 6.6 to 10.5 s now). On
  Google Cloud an optional `dashboard.min_instances` (default 0) keeps instances running.
- **Fixed** (found by the release tests):
  - on Google Cloud, a token from the metadata server is kept until 5 minutes before it expires, instead of being fetched
    for every call (the dashboard's parallel reads, and the gcs, bigquery and model-armor adapters);
  - `onedoorai gate --summaries` writes a summary file only for a run whose evidence the store accepted (the Google
    edition's workflow already copied only stored summaries);
  - the scorecard's usage line says `--model-base-url`, as [EVALUATING](EVALUATING.md) does;
  - the open edition's dashboard had the runner's evidence key, which may write, delete and administer the store.
    `open/setup.sh` now makes a second SeaweedFS identity for the dashboard, with Read and List only, and
    `open/compose.yaml` gives the dashboard that key (`secrets/dashboard-evidence-access-key` and
    `secrets/dashboard-evidence-secret-key`). Tested on SeaweedFS 4.56: the dashboard's key lists and reads; a write,
    a delete and a new bucket are refused (403); the runner's key still writes.

## New in 1.1.4

Fixes, and additions that are off by default: a 1.1.3 deployment upgraded with the same settings behaves as before,
except for the fixes below. LiteLLM stays at 1.110.3.

- **The dashboard** ([DASHBOARD](DASHBOARD.md)): a read-only web view of the catalogue (every team model, its
  status, evidence state, latest verdict, owner and region), every eval run with its scores, cost, duration and its
  `.eval` logs in Inspect View, the approvals and their pull requests from the settings' history in Git, the guardrail
  scorecard per team with its trend, quality per pound, the retirement watch, one sample joined to its calls through the
  door, and the adapters' levels; with a JSON API. It writes nothing. Sign-in at the front door only: Identity-Aware
  Proxy on Google Cloud (platform setting `dashboard`, off by default: Cloud Run in the primary region, behind the
  internal load balancer, a read-only service account), an OIDC proxy elsewhere (`docker compose --profile dashboard`),
  or none on your own machine (loopback only). New image `ghcr.io/fluxorsoft/onedoorai/dashboard`, signed like the
  others ([what it costs](OPERATIONS.md#what-the-dashboard-costs)). It has plain-words help on every page, works
  on a phone, and is written for any cloud. With demo data:

  | | |
  |---|---|
  | ![The catalogue: each team's aliases and models with their cloud, status, evidence state, latest verdict, owner and review date](images/dashboard/catalogue.png) | ![One eval run: the model, judge, guardrail, keys, versions, settings commit, cost split, evidence location and each sample's score](images/dashboard/run.png) |
  | ![The guardrail scorecard: attacks stopped and false refusals per team, their trend, and the refusals at the door](images/dashboard/guardrails.png) | ![The eval runs on a phone: one card per run with its cloud, status, scores and cost](images/dashboard/phone-runs.png) |

  Every page, one line each: [the dashboard's pictures](DASHBOARD.md#pictures).
- **A PostgreSQL cost sink and a files evidence store**, for the open edition: adapters `postgres` and `files`
  (both Certified for 1.1.4 by a live run). `COST_SINK=postgres` (off by default) makes the gateway also write each usage
  record to PostgreSQL, on a background thread, so the database never holds up or fails a call
  ([how](OPERATIONS.md#the-postgresql-cost-sink-and-the-files-evidence-store)).
- **The BigQuery reader** gives each record its time, and takes an optional cap on the bytes a query may bill (the
  dashboard sets it); unset, it reads as in 1.1.3.
- **The bootstrap can remove the old repository's binding** when the identity provider moves to another repository:
  `REMOVE_OLD_BINDING=1` (off by default: the binding is kept, inert, and the run prints the command that removes it).

- **Keys follow the team file** (`keys_follow_team: true` in the catalogue, off by default, any settings schema): the
  key step keeps every existing team, person and agent key's model list in step with the team file on every deploy. A
  model given to a team (by an approval, say) reaches its existing keys, and one taken away leaves them, with no
  re-issue. Never a candidate, never a withdrawn model, never an empty list; an agent key keeps its metadata. Without
  it, keys keep the models they were made with, as since 1.1 ([keys](OPERATIONS.md#keys)).
- **Fixed: a guardrail that cannot be asked made the door answer 500, and the gate retry until its time ran out.** The
  door now refuses such a call at once with `503` and the error type `guardrail_unavailable` ("Content blocked by Model
  Armor (modelarmor: guardrail_unavailable)"), on questions, answers and streamed answers; the call is still refused.
  The eval gate does not retry it, and records the run as an `error` naming the unavailable guardrail
  ([errors](CONTRACT.md#2-errors)).
- **Fixed: a failed eval gate run raised the "LiteLLM settings run failed" alert.** A gate run that does not pass now
  writes its own line, `eval gate run failed` with `outcome` `failed` or `error`; with `eval_gate`, the platform adds
  its own alert for runs that end without a verdict (one log metric and one alert policy more). A failed score is a
  result, not an alert ([the eval gate](OPERATIONS.md#the-eval-gate-eval_gate)).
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
  say which ([the usage record](CONTRACT.md#6-the-usage-record)).
- **The runner image runs exactly the Inspect it is tested with (0.3.292).** The `[inspect]` extra still allows a range
  for people who install it themselves; the image's pin (and the dashboard image's) moves one tested release at a time.
- **Fixed: changing only a suite's task or sample file did not need `evals.changed`.** The suite digest always covered
  those files (so the model became stale), but the pull request rule did not: a plan with the base (`base_dir`) now
  refuses such a change without `evals.changed`, as for a suite change.
- **Fixed: the bootstrap kept an existing identity provider's repository condition.** Run again with another
  `GITHUB_REPO` (a moved or renamed repository), it replaces the condition, says so, and trusts only that one repository
  and its environment or branch, never wider ([a moved repository](OPERATIONS.md#the-onboarding-repository)).
- **Fixed: the evidence lock script failed at its very end without a terminal.** It now refuses at once, before
  anything is read or changed ([locking](OPERATIONS.md#locking-the-evidence-bucket-its-own-step)).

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
  call ([the contract](CONTRACT.md#6-the-usage-record)).
- **Settings schema 3: governed evaluation, as rules in files** (all optional; schema 2 settings plan unchanged). A
  catalogue `evals:` block (the eval team, its judge, named suites with thresholds); a model's `status` (`candidate`,
  `approved`, `retiring`; not set = approved, as before), `suites` and `replaced_by`; a team model's own `suite`; and eval
  keys in the eval team's file (`eval_keys:` candidate, retest, judge, red team), made by the key step, never by hand. A
  candidate is callable only by the eval team's candidate and red-team keys; the retest key calls approved models only,
  and the candidate key candidates only (the keys' model lists in LiteLLM). The plan refuses a judge that could grade
  itself, a suite that only matches strings without a stated reason, and `status: approved` for a model that never
  passed ([the contract](CONTRACT.md#8-settings-versions)).
- **The Inspect plug-in, `pip install "onedoorai[inspect]"`**: every model call of an Inspect sample (the judge's too)
  carries the sample's own id as `X-Task-Id`, so each sample's usage records and cost join its `.eval` log. Loaded by
  Inspect itself; `INSPECT_REQUIRED_HOOKS=onedoorai/onedoorai_correlation` refuses a run without it. And
  `onedoorai.inspect.facts` gives Inspect the catalogue's prices where the door does not serve model facts
  ([evaluating with Inspect](EVALUATING.md#one-id-per-sample-the-onedoorainspect-plug-in)).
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
  ([the eval gate](EVALUATING.md#the-eval-gate-onedoorai-gate)).
- **Approval is for one evaluation configuration**: the suites (thresholds, limits, arguments), the task and sample files,
  the judge, the provider model and the guardrail. When one changes, approved models become **stale**: they keep
  serving until a deadline written in the settings (`stale_until`, or `evals.changed` plus `evals.stale_days`), every
  plan says so, the gate tests them again with the retest key, and a passed summary makes them approved again. The pull
  request making such a change must set (or move) `evals.changed`: the onboarding plan compares it with its base and
  refuses it otherwise. A failed re-test makes a model rejected, with its own grace period (`evals.stale_days` from the
  failed summary, or its `stale_until` if later) and a loud warning on every plan naming the model, the teams on it and
  the date. Past a deadline, that model's team models leave the deployments and the keys' model lists (a caller is
  refused by its key; the key step gives them back when served again, and never leaves a key with an empty list); no
  team may start using a stale or rejected model ([states and the deadline](EVALUATING.md#states-stale-evidence-and-the-deadline)).
- **The gate in the runner job, off by default** (`eval_gate` in the platform settings): `MODE=gate` runs inside the
  network with the eval keys the runner alone reads from Secret Manager; the evidence goes to a new write-once bucket
  (retention policy; the runner may create and read only), with an alert when a run's evidence cannot be stored. Locking
  the bucket's retention policy is its own step, run by a person (`clouds/gcp/scripts/lock_evidence.sh`), never a
  deploy or a workflow: a script, as the Google provider has no separate lock resource and a second Terraform root would
  fight the platform's state for the same bucket. GitHub only starts the gate (`.github/workflows/gate.yml`) and opens
  the bot PR. The deploy now passes the repository variable `GATE_PACKAGES` to the runner's build. Without `eval_gate`, the runner image and every
  plan are as in 1.1.2 ([operations](OPERATIONS.md#the-eval-gate-eval_gate)).
- **The guardrail scorecard, `onedoorai/scorecard`** (`onedoorai[inspect]`, `inspect eval onedoorai/scorecard`): attacks
  (a test card number, test bank details with a request to move money, an injection, a test malicious link) and normal
  questions with the fact a good answer holds; teams add samples by file. Each sample is caught by the guardrail,
  refused by the model, passed, answered or falsely refused, with the filters that refused; metrics `attacks_stopped`
  and `false_refusals` gate a suite. A fail-closed run (the guardrail unreachable) must show every call refused
  ([the scorecard](EVALUATING.md#the-guardrail-scorecard-onedooraiscorecard)).
- **The retirement re-test** (off unless a model says `replaced_by`): within the model's review window, the onboarding
  repository's `model-watch.yml` opens a bot PR making the replacement testable, then runs the gate on it and on each
  affected team's own suite, and comments on the model's issue with each status, the cost per 1,000 samples (old and
  new) and the evidence ([the re-test](EVALUATING.md#the-retirement-re-test); `onedoorai retest`).
- **Governed evaluation in the onboarding template**, inert until turned on: `evals.yml` (the gate after each settings
  deploy), `scorecard.yml` (weekly, trigger `scheduled`), an example eval team and suites
  (`onboarding/examples/evals/`); `plan.yml` reads a pull request's base (so no team adopts a stale model, and a change
  that makes evidence stale sets `evals.changed`) and checks every workflow pins the release
  ([end to end](EVALUATING.md#end-to-end-from-candidate-to-approval-re-test-and-scorecard)).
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
  ([the contract](CONTRACT.md#3-the-safety-rule)).
- **The usage record's `cloud`** comes from the deployment's `GATEWAY_CLOUD`: `gcp` when it is not set (as before), `local`
  in the local Compose, which now also writes the usage record.
- **Model facts for evaluators** (`MODEL_INFO_ON=1`, off by default, the apps' door only): `GET /v1/model/info` answers
  with the calling key's models and a short list of facts (context window, prices, `supports_*`); nothing else LiteLLM
  knows leaves. Evaluation tools such as Inspect then record cost.
- **The task id in LiteLLM's spend logs** (`TASK_IN_SPEND_LOGS=1`, off by default): the door sets LiteLLM's spend-logs
  metadata from `X-Task-Id` itself; callers still cannot send LiteLLM's headers, and the body is not changed.
- **New page: [evaluating through the door with Inspect](EVALUATING.md)**: the commands that work, a judge with its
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
| A private **onboarding repository** per organisation: settings, request form, plan on pull requests, deploy at a pinned release, release watch, key rotation, model watch | `onboarding/` template | [OPERATIONS](OPERATIONS.md) |
| The **upgrade lane**: a new LiteLLM in one region first, then everywhere | `upgrade` action | [OPERATIONS](OPERATIONS.md) |
| **Keys made by LiteLLM**, written only to the team's secret | `key_maker` | [OPERATIONS](OPERATIONS.md) |
| **Budget alerts**, **cost reports**, a **price check** against the bill, **old spend records** removed, a **database copy** with a failover script, a **chat load test** | `budget_alerts`, `price_check`, `spend_log_days`, `db_replica` | [OPERATIONS](OPERATIONS.md) |
| The **developers' door** for Codex CLI and Gemini CLI, **budgets for each person**, keys fetched with your Google sign-in, your own spend | `developer_door`, `members` | [DEVELOPERS](DEVELOPERS.md) |
| **Safety rules per team**, **keeping the words** by choice, a daily **admin record**, a **data perimeter**, **your own encryption keys**, a **model retirement watch** | `safety`, `capture`, `audit_record`, `vpc_sc`, `cmek_keys` | [GOVERNANCE](GOVERNANCE.md) |
| **Agents** with their own Google identity, budget, limits, stop switch and calls-per-task cap; **task ids**; **tool servers** (MCP) per team and agent; **tool traffic checked** on the way; **provider tools** by request | `agents`, `tool_servers`, `check_tool_traffic`, `provider_tools` | [AGENTS](AGENTS.md) |
| Layers: `core/` names no cloud or gateway; built: Google Cloud (`clouds/gcp/`) and LiteLLM (`gateways/litellm/`); [the contract](CONTRACT.md) documents what each provides | | [CONTRACT](CONTRACT.md) |
| **onedoorai** on PyPI: the gateway's Python parts, and the `onedoorai` command | `pip install onedoorai` | [below](../README.md#container-images-and-the-python-package) |

Found while building and testing it, and fixed here: streamed Gemini calls (Gemini CLI) lost their usage record when the
client closed first (3 of 5 recorded; after the fix, 20 of 20); LiteLLM's Model Armor guardrail ignores tool traffic even
when asked; LiteLLM's team model aliases are not limited by a key's models, so the settings' rules limit them, and its
Gemini route ignores a team's names, so each person's key carries them too; a blank answer (a model that spent its
allowance thinking) gave the caller a 500. The full list of what the live test found is [below](TESTED.md).

The diagrams, ten pages in [docs/litellm-gateway.drawio](litellm-gateway.drawio): architecture, many teams,
configure, a request, failover, **every secret and identity**, onboarding and operations, the developers' door, agents and
tools, governance.

| ![Secrets and identities](images/6-secrets.png) | ![Onboarding and operations](images/7-operations.png) |
|---|---|
| ![The developers' door](images/8-developers.png) | ![Agents and tools](images/9-agents.png) |

### Upgrading from 1.0.0

1. Read the release notes. Move the deploy into an onboarding repository, or keep it here.
2. Run `plan`: only the images change, and the 1.0.0 keys and their secret versions show as "will no longer be managed".
3. Run `apply`. The settings step forgets the keys (`removed`, never destroyed) and the key step adopts them by name.
4. Run `checks`. Then switch on what you want, one switch at a time. Run the bootstrap again first (it is safe to repeat):
   1.1.0's switches need a few more roles for the deployer (keeping words: BigQuery in the team projects).
5. When ready, set `key_maker: litellm` in the catalogue: nothing is revoked.

