# Running it day to day

![Onboarding and operations](images/7-operations.png)

Everything here is a switch in the platform's settings (`settings/platform.json` in an onboarding repository, or
`PLATFORM_TFVARS`), off unless set. The names are the variables in
[clouds/gcp/platform/variables.tf](../clouds/gcp/platform/variables.tf).

## The onboarding repository

The gateway's code and an organisation's settings live apart. Make a **private** repository from
[onboarding/](../onboarding/): it pins a gateway release, holds the catalogue, the platform's settings and one file per
team, and runs the gateway's own deploy workflow at that release. Its workflows:

| Workflow | When | Does |
|---|---|---|
| `plan.yml` | every pull request | checks the settings against every rule, offline |
| `deploy.yml` | merge to main, or by hand | `plan`, `apply`, `settings`, `checks`, `upgrade`, `destroy` |
| `release-watch.yml` | Mondays | an issue (or, with `RELEASE_WATCH_TOKEN`, a pull request) when a newer gateway release is out |
| `rotate.yml` | Mondays | a pull request for each team's next key-rotation step |
| `model-watch.yml` | Mondays | an issue a month before a model's review date; with `replaced_by` (since 1.1.3), the retirement re-test of its replacement |
| `evals.yml` | after each settings deploy (since 1.1.3) | the eval gate for what the change needs, and a bot PR with every outcome; inert without an `evals:` block |
| `scorecard.yml` | Mondays (since 1.1.3) | the guardrail scorecard for every model whose suites name it; inert without one |

Keeping settings inside this repository, as 1.0.0 did, still works. Governed evaluation in the onboarding repository is
an example to copy (`onboarding/examples/evals/`); [evaluating](EVALUATING.md#end-to-end-from-candidate-to-approval-re-test-and-scorecard)
walks through it.

**A moved repository.** Run `bootstrap.sh` again with the new `GITHUB_REPO` (or another `GITHUB_ENVIRONMENT`): since
1.1.4 it replaces the identity provider's condition and says what it trusted and what it trusts now, always exactly one
repository with its environment (or its `main` branch), never wider; before, an existing provider kept its old
condition, so the new repository's deploys were refused. The deployer's binding for the old repository stays, inert (the
provider refuses that repository's tokens), and the run prints the command that removes it; with `REMOVE_OLD_BINDING=1`
the same run removes it (a binding that is not there is reported, and the bootstrap goes on).

## Upgrading LiteLLM: the lane

Put a new digest in [gateways/litellm/LITELLM_IMAGE](../gateways/litellm/LITELLM_IMAGE) and run the deploy workflow with
`upgrade`. The migration and the admin service take the new image, then one region's gateway (the first region that is not
the primary one). The runner checks that LiteLLM still accepts the way keys are made (`MODE=probe`), applies the settings,
and the teams served there run their checks. Only then does every region move, and every team's checks run. A failure
stops the lane with the other regions untouched. While both images run, the second region costs one more instance.

## Keys

Keys are made by the key step in the runner (`onedoorai keys`), never by Terraform: a key's value is written to the team's
secret and nowhere else. `key_maker` in the catalogue chooses who picks the value: `litellm` (the default for settings
schema 2) or `terraform` (1.0.0's way, the default for older settings, with a warning on every plan). LiteLLM has announced
that it will stop accepting chosen values; the upgrade lane refuses a LiteLLM that has, until you switch. Switching revokes
nothing.

A key's model list is the team's models when the key is made. `keys_follow_team: true` in the catalogue (off by default)
makes the key step keep every existing team, person and agent key in step with the team file on every deploy: a model
given to the team is added, one taken away is removed, and the step's line for the key says what it `added` and
`taken_away`. Candidates and withdrawn models never go on these keys, an agent key keeps its metadata, and no key is
ever given an empty list (LiteLLM reads it as every model): a key the team file leaves with no model to call is left as
it is, and the line says so. Eval keys and keys made by hand are not touched. A plan (`MODE=plan`) reports a key out of
step as a difference. Without the switch, keys keep the models they were made with, as since 1.1.

Key rotation by pull request: `rotate.yml` in the onboarding repository adds the next key when one is within 7 days of `key_days`, the deploy restarts
the services listed under `restart:` in the team file, and the next run removes the old key. For a key that leaked, run `rotate.yml` by hand with `now:` set to the team: it opens
the pull request for the next key at once; after that deploy, run it again to remove the old key. When a key is removed, the key step also disables the secret's
versions that hold it, so its value is no longer readable. The organisation and the repository must both allow GitHub
Actions to create pull requests (Settings, Actions, General); where that cannot be allowed, a `ROTATE_TOKEN` secret (a
fine-grained token on the repository: contents and pull requests) opens them. `rotate.yml` checks the settings' rules
itself, as GitHub holds `plan.yml` on a pull request opened by Actions until someone approves the run.
`release-watch.yml` opens an issue: GitHub's own token may not change the workflow file that pins the release; give it
a `RELEASE_WATCH_TOKEN` secret (a fine-grained token on the repository: contents, pull requests and workflows) and it
opens the pull request instead.

## Budget alerts (`budget_alerts`)

Every hour the runner writes each team's spend against its budget; an alert per team tells its `owner`, and the platform's
`alert_email`, at 80 and 100 per cent, at most once a day while it lasts.

## Cost reports

The deploy makes these views in BigQuery after its checks ([docs/reports](reports/)): by team and day, team and month,
model and place, task, person, and failures by kind. They never hold questions or answers. Connect Looker Studio, or
anything that reads BigQuery.

## Price check (`price_check`)

Every Monday, last week's gateway cost per team project against the Vertex AI lines of the Cloud Billing export, with an
alert when they differ by more than 10 per cent. A billing administrator turns the export on; give its table as
`price_check.billing_export`. The bill also counts Vertex AI use that does not pass the gateway (RAG Engine's own
embeddings, for example): such a team always differs, and the alert is for a change.

## The eval gate (`eval_gate`)

Off by default; since 1.1.3. With `"eval_gate": {"days": 365}` in the platform settings, and settings schema 3 with an
`evals:` block:

- **Where it runs.** As a mode of the runner job (`MODE=gate`), inside the network, so it reaches the internal door.
  GitHub only starts it (`.github/workflows/gate.yml`, called by an onboarding repository's `evals.yml`, `scorecard.yml`
  and `model-watch.yml`, or run by hand) and holds no key.
- **The image.** The deploy builds the runner with the gate (`GATE=on`: `onedoorai[inspect]` on a Debian base, as
  Inspect's libraries have no Alpine builds). Packages the suites' tasks need, such as `inspect_evals==<version>`, go in
  the repository variable `GATE_PACKAGES`, which the deploy passes to the build. Without `eval_gate` the runner image is
  as before.
- **Keys.** The runner reads `llm-eval-key-candidate`, `llm-eval-key-retest` and `llm-eval-key-judge` (the ones a run
  needs) from the eval team's project with its own identity, the only one allowed (the key step writes them). They never
  leave the job.
- **Evidence.** The bucket `<project>-<name>-evidence`: the runner may create and read objects, never delete them; the
  retention policy keeps each unchanged for `days`; objects are written only if not already there. The `.eval` logs
  hold the suites' prompts and answers: use synthetic or approved data, and give readers the same care as kept words.
  The deploy's own identity manages the bucket; the retention policy is what stops any identity deleting an object
  before its time. Give the eval team read access at most.
- **The alerts.** With `eval_gate`, an alert to `alert_email` when a run's evidence could not be stored (the job's
  `llm eval gate` line says `evidence_stored: false`; that line also carries the run's summary, its only copy), and one
  when a gate run ends without a verdict (`eval gate run failed` with `outcome: error`). A failed score raises no alert.
- **The bot PR.** The workflow copies the run's summaries from the bucket and opens a PR adding them, every outcome (its
  own token; the repository must allow GitHub Actions to open pull requests). Approving a candidate is the next PR,
  `status: approved`.
- **After an approval.** With `keys_follow_team: true` in the catalogue ([keys](#keys)), the deploy gives an approval's
  new alias to the team's existing keys. Without it, keys keep the model list they were made with (as since 1.1): when
  an approval gives a team a new alias, re-issue that team's keys (the rotation steps, or `rotate.yml` with `now:`;
  person and agent keys too) or widen them through the admin service (`/key/update` with the team's models); otherwise
  the new alias is refused at the key (403). An alias that moves to the approved model needs nothing.
- **The bootstrap.** The eval team's project is a team project: list it in the bootstrap's `TEAM_PROJECTS` (the deployer
  needs the same rights there as in any team project), also when it is the gateway project itself.
- **Runs.** `gcloud run jobs execute <name>-config --task-timeout=3600s --update-env-vars="^@^MODE=gate@GATE_ALIASES=candidates@GATE_RUN_ID=<id>"`
  (`GATE_TASKS` for a part of the suites). The job's log has one line per subject, `llm eval gate`, with the status, the
  evaluation type, the trigger and the evidence's address; any outcome but passed fails the job with the gate's own line,
  `eval gate run failed`, whose `outcome` is `failed` (a score below its threshold: a result, in the summary and the bot
  PR) or `error` (no verdict: an error, an incomplete or cancelled run, or evidence not stored). A gate run never says
  `config run failed`, so the settings run's alert is not raised by an evaluation.

### Locking the evidence bucket: its own step

The retention policy is not locked by a deploy or by any workflow: `eval_gate.lock` is refused in the platform
settings, and Terraform leaves the bucket's lock as it finds it. Locking is a separate step, run by a person:

1. Choose the retention period, and deploy it (`eval_gate.days`). It cannot be shortened once locked.
2. Run, with an identity that may change the bucket:

   ```bash
   PROJECT=your-project-id NAME=llmgw DAYS=365 CONFIRM=lock-your-project-id-llmgw-evidence clouds/gcp/scripts/lock_evidence.sh
   ```

   It refuses under GitHub Actions or another CI, without a terminal (gcloud asks its own confirmation before it locks,
   and answers no without one, even with `--quiet`: so run it in an interactive shell, not piped or scheduled), unless
   `DAYS` equals the bucket's current period, and without the confirmation; each refusal comes before anything is read
   or changed (`tests/test_lock_evidence.py` checks each one with a pretend gcloud and a pseudo-terminal).

Why a script and not a Terraform apply of its own: the Google provider has no separate lock resource; the lock is an
attribute (`retention_policy.is_locked`) of the same bucket the platform's Terraform creates and manages. A second
Terraform root holding that bucket would fight the platform's state (two states owning one resource, each planning to
undo the other). So the platform keeps the bucket with the lock ignored, and the one irreversible change is a short,
reviewed script that a person runs once.

What Cloud Storage guarantees once the policy is locked (Google's Bucket Lock documentation): the policy cannot be
removed and its period cannot be reduced, though it can be increased; no object can be deleted or replaced before it has
been kept for the period; the bucket cannot be deleted until every object in it has met the period; the lock cannot be
undone. Nothing more is claimed here.

## The dashboard (`dashboard`)

The read-only dashboard ([DASHBOARD](DASHBOARD.md)): Cloud Run in the primary region only, behind the internal load
balancer with Identity-Aware Proxy, at `https://dashboard.<domain>` inside the network. Turn it on with
`"dashboard": {"members": ["group:..."]}`; the deploy workflow then builds its image with the settings and their Git
history (and rebuilds it on every settings change). Its service account reads the evidence bucket and the usage dataset
and nothing else. With the switch off the platform plans exactly as in 1.1.3.

Before turning it on in a deployment bootstrapped with 1.1.3 or earlier, run `bootstrap.sh` again (same settings): since
1.1.4 it enables the IAP API, makes IAP's service agent (without it IAP answers 412 "The IAP service account is not
provisioned") and gives the deployer `roles/iap.admin` on the gateway project, which the deploy needs to let `members`
through IAP. Nothing else changes.

After turning it on: open `https://dashboard.<domain>` from inside the network (a member of `members`); the first page
after a quiet time takes a few seconds (no instance runs while nobody is looking). With many runs, the first request
to a new instance that needs every run's evidence reads each run's evidence once (on Cloud Run, 1,000 runs: 16.9 s with 1.1.4, 6.6 to
10.5 s with 1.1.5; [DASHBOARD](DASHBOARD.md#google-cloud)); since 1.1.5
`dashboard.min_instances` keeps instances running, which saves their start but not that first read (Cloud Run gives
an idle instance no CPU; [DASHBOARD](DASHBOARD.md#google-cloud)). A person who is not a member gets
IAP's refusal; the app itself refuses any request without IAP's signed header.

Three choices, accepted for 1.1.4:

- **Its own way out to the internet.** The dashboard has no VPC connector, so it reaches Google's APIs and
  `www.gstatic.com` directly, unlike the gateway (whose network has no internet route). It needs that route for one
  thing: IAP's public signing keys (`https://www.gstatic.com/iap/verify/public_key-jwk`), to check the signed header on
  every request. It is safe to leave it so because the service holds no keys or secrets of any kind (no Secret Manager
  access, no API key, no database password), only reads (its roles are the three read roles above), and accepts requests
  only from the internal load balancer (ingress internal load balancer only, default URL off).
- **Settings baked in at deploy time.** The settings folder and a Git history file are copied into the dashboard's image
  when the deploy workflow builds it, and rebuilt on every settings change. So the dashboard shows the settings as last
  deployed, which is what the gateway serves; it needs no deploy key, no clone and no access to GitHub.
- **Partitions and a byte cap, no clustering.** See "Clustering on `task`" below: the usage table stays partitioned by
  day, and every query carries `max_bytes`. A copy of the records clustered on `task` (a scheduled query into a table of
  its own, with its own storage and query cost) is worth adding only if the volumes call for it: when a sample trace or
  a page regularly bills well over the estimate below, or meets the cap.

### What the dashboard costs

List prices, in US dollars, as published by Google in November 2026; figures marked *estimate* are worked out here, not
quoted.

| Item | Governance | Security | Cost |
|---|---|---|---|
| Cloud Run service, minimum 0 instances (`dashboard.min_instances`, since 1.1.5), request-based billing | one service, read-only, in the primary region | its own service account: `storage.objectViewer` on the evidence bucket, `bigquery.dataViewer` on the usage dataset, `bigquery.jobUser`; no key | Tier 1 list prices: $0.000024 per vCPU-second, $0.0000025 per GiB-second, $0.40 per million requests; free each month per billing account: 180,000 vCPU-seconds, 360,000 GiB-seconds, 2 million requests. London (europe-west2) is a Tier 2 region with higher rates. *Estimate:* 2,000 page views a month at about 0.5 s on 1 vCPU and 2 GiB is about 1,000 vCPU-seconds and 2,000 GiB-seconds: inside the free tier; without it, under $0.10 a month |
| Identity-Aware Proxy | who may see it is `members`, in the platform's settings (a reviewed pull request) | every request signed in at the load balancer, and the signed header checked again by the app | no charge for IAP on Google Cloud resources |
| Load balancer | | | the existing internal load balancer: a backend service and a host rule, no new forwarding rule; *estimate:* data processed is a few MB a month. A private DNS zone: Cloud DNS's per-zone monthly price (*estimate:* $0.20) |
| BigQuery queries (usage records) | the dataset is read, never written | `max_bytes` (default 10 GiB) is sent with every query: BigQuery refuses a query that would bill more, and bills nothing for it | on-demand $6.25 per TiB scanned; the first 1 TiB each month is free; at least 10 MB is billed for each table a query reads. The table is partitioned by day, so a page reads only `days` (90) days. *Estimate:* a usage record is about 0.5 KB, so 1 million records in the window are about 0.5 GB: about $0.003 a page that reads them all, and 2,000 such pages a month stay inside the free TiB. The cap bounds any one query at $0.06 (10 GiB). A sample trace reads two days |
| Cloud Storage reads (evidence) | write-once evidence, only read | objectViewer only | Class B operations and no egress inside the region; evidence JSON and `.eval` headers are kept in memory once read (they never change). *Estimate:* well under $0.01 a month |
| The image in Artifact Registry | built from the settings at deploy time | signed like the other images (cosign, on release) | *estimate:* about 0.6 GB at $0.10 per GB a month: about $0.06 a month |

Always on (`dashboard.min_instances: 1`, since 1.1.5, off by default): one instance runs all the time, so no first
request waits for one to start (its CPU is still given only while it answers, so its first page still reads the
evidence: see DASHBOARD, "The first request to a fresh instance"). *Estimate:* about $50 a month for 1 vCPU and 512 MiB in a Tier 1 region with
instance-based rates; the dashboard's default 2 GiB costs more. Check Cloud Run's current prices for your region.

Clustering on `task`: the usage table is made by the log sink, and BigQuery clusters only on top-level columns, so
`jsonPayload.llm_usage.task` cannot be a clustering column. Partitions by day and the byte cap bound the cost instead;
the sample trace reads two days.

PostgreSQL (the open edition's cost sink): the `postgres` container in Compose costs nothing beyond its machine. If you
choose Cloud SQL for PostgreSQL, *estimate:* the smallest shared-core instance in London is about £25 a month with its
disk (the README's trial row for the gateway's own database), more for a dedicated core; the usage table grows by about
0.5 KB a call.

## The PostgreSQL cost sink and the files evidence store

For the open edition (any machine); both off by default.

- **PostgreSQL cost sink.** Make the table, its indexes (one on `task`, for the sample trace) and two roles with
  [postgres.sql](../src/onedoorai/adapters/cost_sink/postgres.sql) (`psql -v writer_password=... -v reader_password=...
  -f postgres.sql`): the gateway's role may INSERT only, the dashboard's SELECT only. Then set `COST_SINK=postgres` and
  `COST_SINK_DSN` (or `COST_SINK_DSN_FILE`, a mounted secret) on the gateway: each usage record also goes to the table,
  on a background thread (up to 10,000 records wait in memory), so a slow or absent database never holds up or fails a
  call. A failed write is logged as `llm cost sink failed` with a running count; the usage line on stdout is written as
  before. The gateway image has the driver (psycopg 3, from LiteLLM).
- **When the database falls behind.** If 10,000 records are already waiting, a new record is dropped from PostgreSQL
  only: its line on stdout (and so any BigQuery or log copy) is kept. Each drop is counted, and the gateway logs
  `{"message": "llm cost sink dropped records", "severity": "ERROR", "dropped": <since the last line>,
  "dropped_total": <since the gateway started>, ...}` on stderr: at the first drop, then at most once a minute while
  drops go on. Watch for it: `docker compose logs gateway | grep "llm cost sink dropped records"`, or alert on it in
  whatever collects your container logs (any such line means the table is missing records; the stdout lines can fill
  the gap). The Google edition's gateway does not set `COST_SINK` (its records reach BigQuery through Cloud Logging), so
  nothing is dropped there; if you run a gateway with `COST_SINK` on Cloud Run yourself, a log-based metric on
  `jsonPayload.message="llm cost sink dropped records"` with an alert above 0 is the same check.
- **Files evidence store.** `onedoorai gate --store files --bucket /srv/evidence` (or `EVIDENCE_STORE=files`,
  `EVIDENCE_DIR`). Write-once: a file is never replaced (a second put of the same file fails, and the gate exits 2), and
  stored files are made read-only. Write-once is the adapter's promise, not the disk's: give the gate create rights and
  the dashboard read rights only, and back the folder up.

## Old spend records (`spend_log_days`)

LiteLLM's own retention deletes spend rows older than this many days. The usage record in BigQuery keeps everything.

## A database copy (`db_replica`)

A copy in the second region, kept up to date. Save the failover details now, while all is well:

```bash
terraform -chdir=clouds/gcp/platform output -json db_failover > db_failover.json
```

To make the copy the database, when the primary region is in trouble:

```bash
clouds/gcp/scripts/db_failover.sh < db_failover.json
```

It promotes the copy, points the database's private name at it, and restarts the gateways. Recent writes not yet copied
can be lost (a few seconds of spend). From then on every plan refuses: an apply would replace the promoted copy, which is
now the live database, with a new copy of the old one.

To come back, when the primary region is well again:

```bash
clouds/gcp/scripts/db_failback.sh < db_failover.json
```

It copies the data from the promoted copy into the primary database (an export and an import through a short-lived
bucket), points the name back at the primary, restarts the gateways, and deletes the promoted copy and the bucket. Writes
between the export and the restart are lost: a few seconds of spend. Run the checks, then `apply`: it makes a new copy.

Measured on trial size: the failover took about 6 minutes, nearly all of it the promotion; the fail-back about 6
minutes; the new copy about 7.5 minutes. The scripts need `gcloud`, and `jq` or Python.

## The database's password (`db_password_round`)

It is never kept anywhere but the database and its secret. If a first install fails between making the database's user and
writing the secret, the gateways cannot sign in ("password authentication failed"); raise `db_password_round` by one and
apply: both get a new password in the same run. Then restart the gateways (`clouds/gcp/scripts/db_common.sh` has
`restart_gateways`, or redeploy). The same rotates the password on purpose.

## The database's connections

Every gateway, developers' door and the admin service keeps a pool of connections to Cloud SQL (5 an instance, one worker
each), and the migration needs 5 more. The plan refuses settings where every instance at its maximum could open more than
the server allows:

```
pool x (regions x gateway_maximum + door regions x door maximum + 1) + 5 <= server limit
```

Two optional settings in `size` (1.1.6), both unset by default and separate:

- `db_max_connections`: Cloud SQL's `max_connections` flag, on the primary and the database copy alike (a copy's value
  must be at least the primary's). Unset, the tier's own default applies and the check uses `db_connections`. From 14
  to 262131; a plan warns when it is more than twice Google's default for the tier's memory (each connection uses memory).
  Only a value outside 14 to 262131 is refused: Google publishes a default for each tier's memory, not a ceiling, so a
  larger value is a warning, not a refusal. To refuse above a limit of your own, change the `db_max_connections`
  validation in `clouds/gcp/platform/variables.tf` and rebuild.
- `db_pool_per_instance`: each instance's pool (LiteLLM's `database_connection_pool_limit`); unset, the image's 5.

**Changing `db_max_connections` restarts Cloud SQL, and its copy**, during the apply. Measured on the trial size
(db-g1-small, 1.1.6): the update took 22 seconds and the gateway lost the database for about 3 of them; chat calls every
3 seconds with a team key all answered (keys and budgets are cached), while anything that must reach the database in
that moment (a new key, the admin's pages) fails and can be retried. Every plan where it is set says so, and `scripts/tf.sh` prints "this apply
restarts Cloud SQL" when a plan changes `database_flags`. Schedule such an apply for a quiet hour.

"About 79 instances a region" in the sizing guide is that guide's assumption (a 400-connection server, 5 connections an
instance, two regions), not a limit in the code: the check above is the limit.

## A load test

`CHECKS=chat-load` on a team's check job: real chat calls, whole and streamed, at `LOAD_PER_SECOND` for `LOAD_SECONDS`,
with the time to a whole answer and to the first streamed words.

## Limits across regions

Each region counts limits in its own Redis, so 60 a minute can allow up to 120 across two regions. Measured: one shared
Redis counts exactly, and adds about 7 ms a Redis call across regions. There is no switch for a shared Redis.
