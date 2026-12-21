# The Azure edition

OneDoorAI on Azure: the same door, rules, keys, usage records and eval gate as the Google Cloud, AWS and open editions,
built on Azure's own services. One region with zone-redundant apps, private networks only; a second region with
failover when `second_region` is set.

| Piece | On Azure |
|---|---|
| The door (what apps call) | Azure Container Apps in an internal environment (no public address), copies spread over zones, at `door.<domain>` (HTTPS, the platform's own certificate) |
| Admin, migrate, runner | Container Apps: the admin service (reached by the runner only), LiteLLM's schema job, the runner job (config step, key step, eval gate, budgets, admin record) |
| Models | Azure OpenAI (`azure-openai` adapter): one resource per model region, its deployments named in the catalogue, reached through a private endpoint with the door's own managed identity (Entra ID); no API key anywhere |
| Guardrails | The open guards (`rules`, `presidio`) by default; Azure AI Content Safety (`azure-content-safety`: Prompt Shields, moderation, and Language for personal data) when chosen |
| Keys | Azure Key Vault (`azure-key-vault`): `<name>--<team>--llm-gateway-key`; the team's app reads its own secret only |
| Database | Azure Database for PostgreSQL (Flexible Server 16, private access): LiteLLM's keys, teams and spend, and the usage records (`postgres` cost sink) |
| Limits | Azure Managed Redis (TLS, password), shared by the door's copies |
| Evidence, admin record | Blob Storage with container immutability (`azure-blob` adapter), write-once; reached by Entra ID from anywhere (the gate workflow lists and copies the evidence), no shared keys, as S3 and GCS; private with `data_perimeter` |
| Schedules | Container Apps scheduled jobs: the drift check, budget levels, the admin record, the price check (`price_check`), the issuers' keys (agents by OIDC) |
| Alerts | Azure Monitor: 5xx, fewer door copies than asked for, database storage, a team at 80% of its budget, the price check's drift |
| No internet route | the door's subnet denies the internet; private endpoints for Key Vault, Azure OpenAI, Content Safety, Redis, Blob and the registry |
| Deploys | `deploy-azure.yml` with GitHub's OIDC (a managed identity with a federated credential, no stored secrets), from the settings repository's `gateway` environment (or its main branch, where the GitHub plan has no environments) |
| Dashboard (off unless `dashboard` is set) | the read-only dashboard beside the door, behind oauth2-proxy (`proxy` sign-in) and Entra ID (or another OIDC provider) at `dashboard.<domain>`; the proxy alone runs in an edge environment with a NAT gateway |

OneDoorAI owns the door, not the roads to it: teams' apps may run in other networks, subscriptions or regions, and
reach the door through the customer's own networking (peering, Virtual WAN, Private Link). The platform lists the
ranges allowed to call it (`app_cidrs`); what an app needs is the door's address, its CA (`door_ca_pem`, `LLM_CA_PEM`)
and its team's key.

What is made where: three resource groups made beforehand by the subscription's owner, `<name>-shared` (state,
registry, records, private DNS), `<name>-region1` and `<name>-region2`. The build identity is Contributor on those three
only, and may give the platform's own identities their roles there, and no other role.

### Azure AI Content Safety

`guardrails = "rules,azure-content-safety"` makes one Azure AI Services resource (local sign-in off, no public access)
and checks each request with Prompt Shields and the moderation categories (hate, self-harm, sexual, violence), and each
answer for personal data with Language. The catalogue's safety rule sets (`injection`, `harmful`, `sensitive_data`, as
on the other clouds) are read by the adapter; `NONE` turns a check off. Only the caller's own words are checked (not
the app's system prompt), and the eval team's judge key gets the same rules without Prompt Shields (the grading text
is the gate's own), as on AWS.

### Agents by OIDC

As on the other clouds: `agent_issuers` names the OIDC issuers (Entra ID is one: `https://login.microsoftonline.com/<tenant>/v2.0`
with the door's application ID URI as the audience). An hourly job in the edge environment fetches each issuer's keys
into the keys vault, because the door has no internet route.

### People: the key desk and the developers' door

The key desk (`keydesk: true` on a member) runs in the edge environment at `keydesk.<domain>`; the developers' door
(`developer_door`) beside the door at `developers.<domain>`. Both as on Google Cloud and AWS.

### Keeping the words (capture)

A team that keeps its words gets its own Blob container (`words-<team>`), readable by its named readers only (Entra
ID object IDs), deleted after `capture.days`. The door writes the words to a file shared with a sidecar, which ships
them with its own managed identity (`python -m onedoorai.words ship`): the door's logs never hold them.

### Your own keys and a data perimeter

`cmk_keys = { swedencentral = "https://<vault>.vault.azure.net/keys/<key>" }` puts your own key (Key Vault, in the
shared resource group) on the database, its copy (a key per region: the key's vault must be in the region it serves)
and the storage accounts. The vault uses Azure RBAC and purge protection; the platform grants its data identity
`Key Vault Crypto Service Encryption User` on it, before anything is encrypted. `data_perimeter = true` closes every public network
path the platform has (the vaults' firewall and the records account included) and the edge environment's way out; the
gate workflow then needs a runner inside the network to read the evidence, and Terraform runs from inside the network
too (`admin_cidrs` is ignored). Both were tested live for 1.1.9 ([TESTED](../../docs/TESTED.md)).

### A second region with failover (`second_region`)

`second_region = { region = "northeurope" }` makes a second network peered to the first, its own Container Apps
environment, Redis and door, and (`db_replica`, a General Purpose `db_sku`) a copy of the database there.

- **The door.** Azure has no failover between private load balancers in two regions, so the address fails over in
  DNS, as on AWS: a job in region 2 checks region 1's door every minute and points the private zone's `door` record at
  region 2's environment when it has failed twice in a row, and back when it answers again (`onedoorai.watch`). The
  record's TTL is 60 seconds.
- **The database.** Every app reaches it as `db.<domain>`. `clouds/azure/scripts/db_failover.sh` (with the platform's
  `db_failover` output on stdin) promotes the copy, points `db.<domain>` at it and restarts the doors;
  `db_failback.sh` copies both databases back into region 1's server (the runner's `MODE=dbcopy`), points the name
  back, restarts the doors and deletes the promoted copy. The next `deploy.sh platform` makes a new copy. Keep the
  `db_failover` output somewhere before you need it.
- **What stays in region 1.** Key Vault, Azure OpenAI, Content Safety and the records are reached through region 1's
  private endpoints over the peering; the key desk, the developers' door, the dashboard, the admin service and the
  jobs stay in region 1. Set `openai_regions` to put a model resource in region 2 as well.

Tested live (2026-12-20, Sweden Central and North Europe, a call every two seconds through the door): with region 1's
door stopped, the watcher moved `door.<domain>` to region 2 in about 70 seconds and calls failed for about
1 minute 50 seconds in all (the watcher's two failed checks, then the record's 60-second TTL); moving back when region
1 answered again lost no call. The door-down alert e-mailed about 7 minutes after the stop (Azure Monitor's metric
delay). The database failover (promote, point, restart) took under 2 minutes and lost no call; the failback (copy
back, point, restart, delete the copy) took 3 minutes and lost one call in 300 (a 503 "authentication database
temporarily unreachable" while the name moved back; the next call, 11 seconds later, was answered), and region 1's
database then held exactly the promoted copy's records.

### The edge in another region (`edge_region`)

The edge environment (the dashboard's sign-in, the key desk, the issuers' keys and the price check: what must reach the
internet) normally sits in region 1's network beside the core. `edge_region = { region = "northeurope" }` puts it in
its own network in that region instead, peered to region 1's and linked to the same private DNS zones, with the NAT
gateway there: the sign-in proxy still reaches the dashboard, and the key desk the vaults, privately. Use it where the
subscription's Container Apps quota allows one environment per region. It uses `resource_groups.region2`; its
`vnet_cidr` (default `10.92.0.0/16`) must not overlap the others.

### The upgrade lane (`deploy.sh upgrade`)

With a second region: the new images are built, the migration, the admin service and region 2's door take the new
door image first (`canary_door`), the key probe and the settings run, and only then does region 1's door move. A
failure stops the lane with region 1 untouched.

Tested live (2026-12-20): with a good image, region 2's door and the admin service moved first and region 1's door four
minutes later, after the probe and the settings passed; a load through the door lost no call. With an image that could
not start, the admin service's new revision never became ready and the lane stopped; region 1's door kept serving on
the old image throughout, and region 2's door kept answering on its last healthy revision (Container Apps does not move
traffic to a revision that fails to start). The admin service has no working new revision, so keys cannot be changed
until you put things right: fix the image, or go back to the earlier LiteLLM digest, and run `deploy.sh all`.

## What it costs (Azure retail list prices, GBP, Sweden Central, checked 2026-12-20)

While it is up, at the defaults (one region), about **£0.35 an hour**, before model tokens:

| Item | Price | At the defaults |
|---|---|---|
| Container Apps (consumption) | about £0.07 per vCPU-hour and £0.009 per GiB-hour, after a monthly free grant | door 2 x (1 vCPU, 2 GiB), admin; jobs only while they run |
| Private endpoints | £0.0076 per endpoint per hour | about 8: £0.06/h |
| Container Registry Premium | £1.27 a day | £0.053/h (Basic, `registry_sku = "Basic"`, is £0.13 a day and pulls through the NAT gateway) |
| PostgreSQL Flexible B1ms | £0.015/h | General Purpose D2ds v5 (standby or a copy) £0.143/h each |
| Azure Managed Redis B0 | £0.013/h | |
| Key Vault, Blob, Log Analytics | pennies at test volumes | |
| Models | gpt-4.1-mini (Global Standard) $0.40 / $1.60 per million input / output tokens | pennies for tests |

The dashboard, when on, adds a NAT gateway (£0.034/h plus £0.034 per GB) and two small apps. A second region adds a
second environment, Redis and door, and its database copy (General Purpose). Tear it down the same day after a test.

## Deploy

1. Once per subscription, by its owner: the three resource groups, and an identity for the build with the rights
   above (Contributor on the groups, and Role Based Access Control Administrator there, limited by a condition to
   the platform's roles). The resource providers the platform uses must be registered (App, CognitiveServices,
   DBforPostgreSQL, Cache, KeyVault, Storage, Network, ContainerRegistry, ManagedIdentity, Insights,
   OperationalInsights).
2. Once per subscription, as the build identity: `AZURE_SUBSCRIPTION_ID=<id> clouds/azure/scripts/bootstrap.sh` (the
   state account and the registry, named from the subscription's ID).
   Check the subscription's Container Apps quota first (Quotas, Azure Container Apps, Managed Environment Count): the
   platform needs 2 environments in its region (core and edge), plus 1 in the second region. New subscriptions may
   start at 1 per region; raise it there before the first deploy.
3. Settings: a folder like `settings/azure-example` (teams with `cloud: azure`, Azure OpenAI models, the Azure adapters).
4. `clouds/azure/scripts/deploy.sh all` (signed in with `az login`, and `ARM_*` for Terraform): verifies LiteLLM's image
   signature (cosign 3 or newer: 2.x cannot read the new signature format), builds and pushes the door and runner
   images, applies `clouds/azure/platform`, runs LiteLLM's migration, makes the usage database (`MODE=dbinit`), applies the settings and keys (`MODE=apply`), then restarts the
   doors. Or run the `deploy-azure` workflow, which does the same with the deploy identity.
5. An app calls `https://door.<domain>/v1` with its team's key, read from its secret with its managed identity.

Settings that change the platform: `platform.tfvars` (`PLATFORM_TFVARS`), for example `door_count`, `models`,
`openai_regions`, `guardrails`, `eval_gate`, `evidence_retention_days`, `app_cidrs`, `admin_cidrs`, `alarm_email`,
`github_repository`, `deletion_protection`, `dashboard`, `second_region`.

Every `az` call in the scripts names the subscription: a login that sees other subscriptions never touches them.

### The dashboard

As on AWS, the dashboard uses the open edition's sign-in: oauth2-proxy with the customer's OIDC provider; on Azure
that is usually Entra ID.

1. An app registration with the redirect URI `https://dashboard.<domain>/oauth2/callback` (web), a client secret,
   and, to let one group in, group claims (`allowed_group` then names the group's object ID).
2. In `platform.tfvars`: `dashboard = { oidc_issuer = "https://login.microsoftonline.com/<tenant>/v2.0", client_id = "...",
   email_domains = ["example.com"] }` (optional: `allowed_group`, `email_claim`, `cpu`, `memory`, `days`), and `admin_cidrs`
   with the address you deploy from. With Entra ID set `email_claim = "preferred_username"`: the sign-in name, on a
   domain the tenant has verified; the `email` claim is missing for users without a mailbox, and they would be refused.
3. Deploy with `DASHBOARD=on DASHBOARD_CLIENT_SECRET=...`: the images step builds the dashboard (settings and Git
   history baked in) and copies oauth2-proxy (the pinned digest of `local/compose.yaml`) into the registry; after the
   apply, `deploy.sh` puts the client secret into the platform's vault itself, so it is never in a plan or the state.

What it makes: an edge environment whose only way out is a NAT gateway, for the sign-in app; the dashboard app beside
the door, whose ingress takes the edge subnet only, reading usage with the read-only database user and the evidence
with Storage Blob Data Reader. The door's subnet keeps no route out.

People sign in at Entra's own page, so the tenant's own rules apply there (multi-factor sign-in included); a person
outside `allowed_group` signs in at Entra and is refused by the proxy (403). The dashboard trusts only its own ingress,
and the ingress takes only the sign-in proxy's subnet: a request from anywhere else, even inside the network and with a
forged `X-Forwarded-Email`, is refused. With `edge_region` the edge's network is linked to the core environment's
private zone, so the proxy finds the dashboard there as well.

### Deploying from GitHub (no stored secrets)

1. `github_repository = "<owner>/<repository>"` in `platform.tfvars`, then one `deploy.sh platform` from a laptop: it
   makes the managed identity `<name>-deploy` with a federated credential that only that repository's `gateway`
   environment matches (set `github_subject_prefix` for a repository with immutable subjects, as on AWS), and gives it
   Contributor on the three groups, AcrPush on the registry, Storage Blob Data Contributor on the state container,
   Key Vault Secrets Officer on the two vaults and Storage Blob Data Reader on the evidence container.
2. The subscription's owner gives that identity the same limited role-assignment right as the build identity
   (output `deploy_identity` has its principal ID): Terraform never gives that right itself.
3. In the repository: an environment named `gateway` (with required reviewers), the secrets `AZURE_CLIENT_ID` (output
   `deploy_identity`), `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID`, and the variables `SETTINGS_DIR`,
   `PLATFORM_TFVARS`, `AZURE_REGION`. Where your GitHub plan has no environments: `github_environment = ""` (main branch
   only), as on AWS.
4. Run `deploy-azure`. A GitHub-hosted runner's address is not in the vaults' firewall: `deploy.sh` adds the runner's
   address for the run and takes it out again at the end (a machine already in `admin_cidrs` is left as it is). Tear
   down from a laptop: a destroy run by the deploy identity would delete it partway through.

Tested live (2026-12-20): `deploy-azure` from a GitHub-hosted runner (sign-in by OIDC, images, apply, jobs, both
doors restarted) and the `gate` workflow (the gate job inside the network, the evidence listed and copied from Blob).

## Tear down

`clouds/azure/scripts/deploy.sh destroy` (with `deletion_protection = false` applied first). Then check that the three
resource groups hold nothing of the platform's. Running destroy again on an empty platform is safe, and it works with
`data_perimeter` on (the vaults' secrets, which no machine outside the network can read, go with their vaults). Your
own key vaults (`cmk_keys`) are yours to delete when nothing uses them. The state account
and the registry (bootstrap) are deleted by hand when the subscription is done.

The records' account (`<name>rec<suffix>`) is not destroyed: its blobs are kept for `evidence_retention_days` by the
containers' immutability policies. `destroy` takes it out of Terraform's state first. When the retention has ended
(and with `lock_records = false`), delete it:

    az storage account delete -n <account> -g <name>-shared --subscription <id> --yes

## Tests

`terraform -chdir=clouds/azure/platform test` plans the platform offline with a mock provider: the defaults (identity
sign-in only, no internet route, private environments), Content Safety when chosen, the eval gate's locked container,
every switch off, the dashboard behind its proxy, LiteLLM's switches, the second region with its watcher and the
upgrade lane, the edge in another region, kept words, your own keys granted before use, the database's name with one
region, the deploy identity, and what is refused (images not pinned by digest, a copy of the
database on a Burstable server). The adapters' tests are in `tests/test_azure_adapters.py`, the watcher's in
`tests/test_watch.py`; the config step's Azure OpenAI rows in `gateways/litellm/config/tests/azure.tftest.hcl`.
