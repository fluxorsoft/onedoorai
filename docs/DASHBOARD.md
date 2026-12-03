# The OneDoorAI dashboard

A read-only view of governed evaluation: which models serve which teams and on what evidence, every eval run, the
approvals and who made them, how the guardrails perform, what quality costs, which models are leaving, and one
sample's calls through the door. It writes nothing: approvals are pull requests, and the settings, the evidence store
and the cost sink are only read. New in 1.1.4, off by default.

- [Pictures](#pictures)
- [Pages and the API](#pages-and-the-api)
- [Where its data comes from](#where-its-data-comes-from)
- [Sign-in](#sign-in)
- [Run it on your machine](#run-it-on-your-machine)
- [Compose](#compose)
- [Google Cloud](#google-cloud)
- [Built for more than one cloud](#built-for-more-than-one-cloud)
- [Inspect View](#inspect-view)
- [Security](#security)
- [What it costs](#what-it-costs)
- [Help and the look](#help-and-the-look)
- [Settings](#settings)

## Pictures

With the demo data (synthetic: example.com people, an example bucket), from `scripts/dashboard_screenshots.py`: a
1,440 x 900 window, light theme, device scale 2, and a 375 px phone. Run the script again after any change to the
dashboard's look, before a release.

| Page | Picture |
|---|---|
| The catalogue: each alias and model with its cloud, status, evidence state, latest verdict, owner and review date | ![The catalogue page with two tables of aliases and models and their coloured status badges](images/dashboard/catalogue.png) |
| Eval runs: every run with its cloud, status, scores against thresholds, cost and logs | ![The eval runs page with the filter and a table of runs, an error run's scores in grey](images/dashboard/runs.png) |
| One run: model, judge, guardrail, keys, versions, commit, cost split, evidence, samples | ![One eval run's details and its samples, each scored "correct (C)"](images/dashboard/run.png) |
| One sample: its question, target and answer, and its calls through the door | ![One sample's words and the usage records of its two calls](images/dashboard/sample.png) |
| Approvals: what is waiting, what is approved on which summary, the history in Git | ![The approvals page: a waiting candidate, the approving summary and the pull request history](images/dashboard/approvals.png) |
| Guardrails: attacks stopped and false refusals per team, with their trend | ![The guardrail scorecard cards per team with a trend line and the refusals at the door](images/dashboard/guardrails.png) |
| Quality per pound: score and cost per 1,000 samples, Inspect's and the gateway's | ![The quality per pound table with dollars and pounds](images/dashboard/quality.png) |
| Adapters: each kind with its adapters, their cloud and level | ![Adapter cards per kind with cloud chips and certified or community levels](images/dashboard/adapters.png) |
| Help: how a model gets approved, in six steps | ![The help page's six numbered steps from proposed to retired](images/dashboard/help.png) |
| A phone: the runs as cards, and the menu | ![The eval runs on a phone as cards](images/dashboard/phone-runs.png) ![The phone menu open with every page](images/dashboard/phone-menu.png) |

```bash
pip install playwright pillow && playwright install chromium
python scripts/dashboard_screenshots.py --server-python <a Python with onedoorai[dashboard] and uvicorn>
```

## Pages and the API

| Page | Shows | API (JSON, GET) |
|---|---|---|
| Catalogue `/` | every team model (alias): its catalogue model, status, evidence state, latest verdict, owner, region, deadline; every catalogue model | `/api/catalogue` |
| A model `/models/<name>` | a catalogue model or a team model (`<team>-<alias>`): every evidence summary, its runs in the store | `/api/models/<name>`, `/api/evidence/<store folder>` |
| Eval runs `/runs` | every gate run, newest first: tasks, scores against thresholds, samples, cost, duration, the `.eval` file and Inspect View | `/api/runs`, `/api/runs/<eval id>` |
| Approvals `/approvals` | candidates and models waiting for evidence; approved models and the summary that approves each; the history in Git (status changes, team model moves, summaries added) with the pull request and its author | `/api/approvals` |
| Guardrails `/guardrails` | per team: attacks stopped and false refusals from the scorecard's runs, with their trend; refusals at the door by filter, from the usage records | `/api/guardrails`, `/api/guardrails/<team>` |
| Quality per pound `/quality` | each subject's newest verdict: its score, and the cost per 1,000 samples as Inspect counted it and as the gateway recorded the same calls | `/api/quality-per-pound` |
| Retirement watch `/retirements` | models near `review_by`, retiring, or with `replaced_by`; the replacement's state and the teams' re-test verdicts | `/api/retirements` |
| A sample `/samples/<eval id>/<uuid>` | one sample (its input, target and answer) joined to its calls by `task` (`<eval id>.<sample uuid>`): key, model, tokens, cost, seconds, the guardrail's verdict | `/api/samples/<eval id>/<uuid>` |
| Adapters `/adapters` | each adapter's level and last live pass (`adapters/*/*/level.yaml`), what this dashboard has installed | `/api/adapters` |
| Help `/help` | plain words for someone new: what OneDoorAI is, the words used, how a model gets approved, how to read each page, questions people ask, who to ask. Every page links its own section (the `?` by its title) | |
| | | `/healthz` (no sign-in) |

Every page and every answer is a GET. Prices are in US dollars, as the catalogue and LiteLLM give them;
`DASHBOARD_GBP_PER_USD` adds pounds at a rate you choose.

## Where its data comes from

| Source | Read with | Google Cloud edition | Elsewhere |
|---|---|---|---|
| Settings (catalogue, team files, evidence summaries) | files | baked into the image at deploy time | a mounted folder |
| Their history in Git | `git log` and `git show` only, or a history file | a history file baked in at deploy time | a mounted clone or mirror |
| Evidence (evidence JSON, `.eval` logs) | the evidence store's `list` and `get` | `gcs` | `files` |
| Usage records | the cost sink's `query`, and its `aggregate` when it has one | `bigquery` | `postgres` |
| Adapter levels | files | baked in | baked in |

Evidence is write-once, so evidence JSON and `.eval` headers are kept in memory once read; listings, the settings and
usage records are kept for 60 seconds. Usage records are read for the last `DASHBOARD_DAYS` (90) days. The sample
trace reads two days around the run. The guardrails and quality pages ask the cost sink for sums (`aggregate`: refusals
by team and filter; the cost of the runs shown), so their answer stays small with a million records (live test 1.1.4:
adding up 100,000 records in Python took over 3 s); each such query carries the byte cap too. A cost sink without
`aggregate` is read record by record and added up by the dashboard, as before. Evidence is read 16 documents at a time.

Usage records since 1.1.6 (schema 3) say where each cost came from (`cost_source`: provider, configured or derived;
[CONTRACT](CONTRACT.md)). The dashboard does not show it in 1.1.6: costs on its pages add up every source alike. A
derived cost (a vLLM model priced from GPU hours) is an estimate; read `cost_source` in the records themselves.

## Sign-in

Sign-in happens at the front door, and there are no roles in the open dashboard: everyone signed in sees every page.
There is no in-app sign-in and there are no team-scoped views. Approvals never depend on the dashboard: they are pull
requests.

| `DASHBOARD_AUTH` | The front door | The app checks, on every request but `/healthz` |
|---|---|---|
| `iap` | Identity-Aware Proxy (Google Cloud edition) | IAP's signed header `x-goog-iap-jwt-assertion` with the `google` identity adapter: signature (ES256), issuer, audience `DASHBOARD_IAP_AUDIENCE`, expiry |
| `identity` | any front door that passes a signed token | the token in `DASHBOARD_TOKEN_HEADER` (default `Authorization: Bearer`), verified by the identity adapter `DASHBOARD_IDENTITY` against `DASHBOARD_AUDIENCE` |
| `proxy` | an OIDC proxy such as oauth2-proxy | the request comes from the proxy (`DASHBOARD_PROXY_FROM`: addresses or networks) and carries its user header (`DASHBOARD_USER_HEADER`, default `X-Forwarded-Email`). The dashboard must be reachable through the proxy only |
| `none` (default) | nobody | the dashboard listens on a loopback address only (refused at start otherwise), and answers loopback clients only |

A refused request gets 401 (no or a bad sign-in) or 403 (not from the proxy, or not from this machine). The client's
address is the connection's own: a forwarded-for header never changes it.

## Run it on your machine

```bash
pip install "onedoorai[dashboard,postgres]"
EVIDENCE_STORE=files EVIDENCE_DIR=/srv/evidence COST_SINK=postgres COST_SINK_DSN=postgresql://usage_reader:...@127.0.0.1/usage \
  onedoorai dashboard --settings path/to/onboarding/settings --adapters path/to/onedoorai/adapters
# http://127.0.0.1:8080  (no sign-in: this machine only)
```

`onedoorai dashboard --check` reads the settings and stops. Without a store or a sink the pages still answer and say
what is missing.

## Compose

`local/compose.yaml` has the dashboard under the `dashboard` profile, off unless asked:

```bash
export OIDC_ISSUER=https://id.example.com OIDC_CLIENT_ID=... OIDC_CLIENT_SECRET=... DASHBOARD_EMAIL_DOMAINS=example.com
export DASHBOARD_COOKIE_SECRET="$(python3 -c 'import os, base64; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
export ONEDOORAI_REPO=/path/to/your/onboarding/clone ONEDOORAI_SETTINGS=settings ONEDOORAI_EVIDENCE=/path/to/evidence
docker compose -f local/compose.yaml --profile dashboard up -d
# http://127.0.0.1:4002  (oauth2-proxy signs you in; the dashboard itself has no published port)
```

What the live test of 1.1.4 found you need (reference VM, Keycloak as the provider):

- Register `http://127.0.0.1:4002/oauth2/callback` as the client's redirect address, and let only your email domain in
  (`DASHBOARD_EMAIL_DOMAINS`): a user of another domain signs in at the provider and is then refused (403).
- oauth2-proxy reads the provider's discovery document at `OIDC_ISSUER` from inside its container, and your browser is
  sent to the same issuer: a hosted provider is reachable at one address from both. A test provider on your own machine
  (`http://127.0.0.1:8081/...`) is not reachable by that address from the container; then also set, in a Compose
  override for `dashboard-signin`, `OAUTH2_PROXY_SKIP_OIDC_DISCOVERY=true` with `OAUTH2_PROXY_LOGIN_URL` (the browser's
  address) and `OAUTH2_PROXY_REDEEM_URL` and `OAUTH2_PROXY_OIDC_JWKS_URL` (the container's address of the provider).
- The clone and the evidence folder must be readable by the dashboard's user (65532): a clone made under a strict
  umask (`077`) answers 500 on every page until `chmod -R go+rX` (the log says `PermissionError`).

The dashboard answers only oauth2-proxy's address on the Compose network (`DASHBOARD_PROXY_FROM`). The clone and the
evidence folder are mounted read-only. Usage records come from PostgreSQL when `COST_SINK=postgres` and `COST_SINK_DSN`
are set (a role with SELECT only: [OPERATIONS](OPERATIONS.md#the-postgresql-cost-sink-and-the-files-evidence-store)).

## Google Cloud

Platform setting `dashboard` (off by default; nothing is made without it):

```json
"dashboard": {"members": ["group:risk@example.com", "group:platform@example.com"]}
```

| Field | Default | |
|---|---|---|
| `members` | `[]` | who may sign in through IAP (`user:`, `group:`, `domain:`) |
| `domain` | `dashboard.<domain>` | its private name on the internal load balancer |
| `memory` | `2Gi` | |
| `maximum` | 2 | instances; none run while nobody is looking |
| `min_instances` | 0 | (since 1.1.5) instances kept running, so nobody waits for one to start; from 0 to `maximum` |
| `max_bytes` | 10 GiB | the most one usage query may bill; BigQuery refuses a bigger query and bills nothing for it |
| `days` | 90 | how far back usage records are read |

What the platform makes: one Cloud Run service **in the primary region only** (IAP on a cross-region internal
Application Load Balancer supports one serverless endpoint group per backend service), its own service account, a
backend service with IAP on the existing internal load balancer, a host rule, a private DNS zone, and IAP access for
`members`. The deploy workflow builds the dashboard's image with the settings and their Git history baked in (the
onboarding repository is checked out with its whole history), and rebuilds it on every settings change. Its service
account may read the evidence bucket (`roles/storage.objectViewer`, when `eval_gate` is on) and the usage dataset
(`roles/bigquery.dataViewer`, and `roles/bigquery.jobUser` to run queries). It holds no key and has no access to the
admin service, the database, Secret Manager or the LiteLLM admin API.

If the primary region is down, the dashboard is down with it; the doors are not affected.

**The first request to a fresh instance.** With many runs, a new instance reads each run's evidence once (the runs and
guardrails pages need all of it); after that every page is fast, because evidence never changes and is kept in memory.
Since 1.1.5 the dashboard reads 64 documents at once (`DASHBOARD_READERS`) and starts reading as soon as it starts
(`DASHBOARD_WARM`, on by default); a page asked meanwhile waits for that read. Measured with the tests' fixture (1,000
runs, a store answering in 50 ms a read): the first `/runs` took 3.7 s before, 1.2 s now, and 0.45 s when the
instance had started 5 s before the first request. On Cloud Run (live test, 1,000 runs, 1 vCPU, a new instance's
first `/runs`): 16.9 s with 1.1.4, 6.6 to 10.5 s with 1.1.5. Cloud Run gives an instance CPU only while it answers a
request (`cpu_idle`), so the read started at start-up mostly waits for the first request. `dashboard.min_instances: 1`
(an instance that runs all the time, about $50 a month for 1 vCPU and 512 MiB; more with the default 2 GiB) saves the
instance's start, but for the same reason its first page still does the reading (live test: the runs page took 8.4 s
over 17 runs after the kept instance had been idle for ten minutes, the API's runs 0.09 s after it). In Compose
the dashboard has its CPU all the time, so the read finishes soon after a start.

## Built for more than one cloud

The pages are written for any cloud, so another edition (Azure, AWS, Alibaba, Oracle, or your own servers) changes
data, not templates:

- **Words.** Labels say provider, region or location, evidence store, cost records and identity. A product name (a
  model provider, a bucket service, a sign-in proxy) appears only as data: an adapter's name, a model's name, a URI. A
  test (`test_templates_name_no_cloud_products`) keeps product names out of the templates.
- **A Cloud column** on the catalogue, the eval runs (with a cloud filter: `/runs?cloud=`, `/api/runs?cloud=`), quality
  per pound and the sample trace. A model's cloud is its catalogue entry's `cloud:`, else its model provider adapter's
  (`cloud` on the adapter's class, read by `core.adapters.cloud_of`); a usage record carries its own `cloud`.
- **One neutral chip** for every cloud and provider: no brand colours or logos. Each chip carries `data-cloud`, so a
  small text label per cloud can be added later in the style sheet alone.
- **Evidence locations** are shown as the store gives them, whatever the scheme (`gs://`, `s3://`, `https://`,
  `file://`).
- **Adapters** are grouped by kind, each with its cloud (or `any`), ready for many adapters per kind.
- **Money** is in US dollars, as the catalogue and LiteLLM give it, with a local currency beside it at a configured rate
  (`DASHBOARD_GBP_PER_USD`); no cloud's pricing words.

## Inspect View

Each run's **Inspect View** link opens Inspect's own log viewer on that run's `.eval` files: a static, read-only
bundle that the dashboard makes on first use with Inspect's `bundle_log_dir` (in its own cache folder; the newest 10 are
kept) and serves behind the same sign-in. There is no view server, so the Host header check of `inspect view` does not
apply. The `.eval` link downloads the file, to open with `inspect view` on your own machine. `DASHBOARD_VIEW=off` keeps
the download links only.

## Security

- **Read-only.** Every route is a GET; the app reaches the evidence store through `list` and `get` (and `uri`, which
  only works out a file's name) and the cost sink through `query` and `aggregate` (both only read), and holds no key.
  Tests prove both.
- **Words.** Usage records hold none. `.eval` logs hold the suites' samples, which are synthetic or approved data by
  rule; a sample's input, target and answer are shown on the sample page only. Everything shown is escaped.
- **Headers.** A content security policy (scripts from the dashboard only, no inline script; htmx is served by the
  dashboard), `X-Frame-Options: DENY`, `nosniff`, no referrer, no caching of pages. Inspect View pages keep Inspect's
  own policy.
- **Logs.** Access lines name the path; never a token or a header's value.
- **Egress (Google Cloud), accepted.** The service has no VPC connector: it reaches Cloud Storage, BigQuery and Google's
  IAP keys (www.gstatic.com) directly. Why: the app checks IAP's signed header on every request against IAP's public
  keys, which are fetched from www.gstatic.com, and the platform's network has no internet route. Why that is safe: the
  service holds no keys or secrets of any kind (no Secret Manager access, no API key, no database password), it only
  reads (`storage.objectViewer`, `bigquery.dataViewer`, `bigquery.jobUser`), and it takes requests only from the
  internal load balancer. It can read only what its service account may.
- **Settings baked in, accepted.** On Google Cloud the settings and their Git history are copied into the image at
  deploy time, so the service needs no deploy key, clone or GitHub access; it shows the settings as last deployed (what
  the gateway serves), and every settings change rebuilds it.
- **Usage queries, accepted.** The usage table is partitioned by day and every query carries the byte cap
  (`max_bytes`); it is not clustered on `task` (the log sink's table cannot be). A copy clustered on `task` is for
  later, only if volumes need it ([OPERATIONS](OPERATIONS.md#the-dashboard-dashboard)).

## What it costs

[OPERATIONS: what the dashboard costs](OPERATIONS.md#what-the-dashboard-costs).

## Help and the look

`/help` explains everything in plain words for a reader with no AI background; the last section names who to ask:
`DASHBOARD_HELP_CONTACT` (plain text), else "your platform team". The pages follow the getpipewright.dev look (navy bar,
Space Grotesk headings, JetBrains Mono for names and numbers) with the OneDoorAI door as the mark and favicon. They work
from a 320 px phone to a 2,560 px screen: on a phone the pages fold into a menu button and the catalogue and runs become
one card per row; wider tables scroll inside their own box. Light by default, dark when the system asks. The fonts are
in the package (SIL Open Font License, `static/fonts.LICENSE.txt`): the pages load nothing from the internet, and the
content security policy stays `script-src 'self'; style-src 'self'; font-src 'self'`.

## Settings

Every setting is a flag of `onedoorai dashboard` or an environment variable; `onedoorai dashboard --help` lists them:
`DASHBOARD_SETTINGS`, `DASHBOARD_HISTORY`, `DASHBOARD_ADAPTERS`, `EVIDENCE_STORE` with `EVIDENCE_BUCKET` or
`EVIDENCE_DIR`, `COST_SINK` with `USAGE_DATASET` or `COST_SINK_DSN` / `COST_SINK_DSN_FILE`, `DASHBOARD_MAX_BYTES`,
`DASHBOARD_DAYS`, `DASHBOARD_HOST`, `DASHBOARD_PORT`, `DASHBOARD_AUTH` and its settings above, `DASHBOARD_VIEW`,
`DASHBOARD_GBP_PER_USD`, `DASHBOARD_HELP_CONTACT`, `DASHBOARD_CACHE`; since 1.1.5 `DASHBOARD_WARM` (on: read every
run's evidence at start; off: on the first page that needs it), `DASHBOARD_READERS` (documents read at once, default
64), and `EVIDENCE_STORE=s3` with `EVIDENCE_BUCKET`, `EVIDENCE_S3_ENDPOINT` and its credentials ([EVIDENCE-S3](EVIDENCE-S3.md)).

**Prompt injection not checked** (since 1.1.5): on the open edition, every usage record says whether the door checked
prompt injection (`prompt_injection`: `off` or the classifier's model). The guardrails page counts, per team, the calls
of the last `days` that went through a door with its classifier off, and marks the team in amber. Its data comes from
the cost sink (`aggregate("prompt_injection")` on PostgreSQL, or the records themselves).

`onedoorai dashboard history --settings <folder in a clone> --out history.json` writes the settings' history as a file,
for a dashboard with no clone.
