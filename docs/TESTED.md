# What was tested, and what was not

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

**1.0.0 as it is now, every change** ([ci.yml](../.github/workflows/ci.yml)): the image as it ships, with the real LiteLLM,
pretend models and a pretend Model Armor: what was shown to Model Armor, forbidden words in every place a request can
hold them, answers streamed and whole, skipped and failed checks, long requests. The same tests fail on the first
build's setup.

**1.0.0 as it is now, the real Model Armor** in `europe-west2` and `europe-west1`: normal questions and answers count as
a full check; 120,000 characters, in English and in Japanese, are checked whole; 300,000 come back as skipped, and are
refused; an injection after 119,000 harmless characters is found.

**1.0.0 as it is now, deployed whole** on 22 November 2026 from the published images (the runner with our settings
added), trial size, two regions: all 35 checks ([apps/check.py](../apps/check.py)) as each of the two teams, with real
models and the real Model Armor; a streamed answer with a card number is blocked, and a clean one passes; the settings
plan finds no change. The failover, drift, rotation, alert and load tests above ran on the first build, and were not
repeated.

**1.1.5, the open edition, live** on 2 December 2026: one Linux VM (4 vCPU, 16 GB, no GPU) with `open/compose.yaml`
and the published image recipes, built on the VM:
- **The door with the classifier on a CPU**: all three layers on, the start-up self-test passed, 3.3 GB of memory, no
  outbound connection at start. A card number and personal data refused by name; injection attempts refused by the
  classifier and the rule check; a streamed answer carrying a National Insurance number refused with nothing sent; normal
  questions answered. About 5 seconds a check on that CPU (the VM's 4 vCPU; the "about 4 seconds" in
  GUARDRAIL-FINDINGS is the laptop CPU). One attack passed every layer ([GUARDRAIL-FINDINGS](GUARDRAIL-FINDINGS.md#known-limit-seen-in-the-release-test)).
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

**1.1.9, the Azure edition, live** on 20 and 21 December 2026, in Sweden Central with North Europe as the second region
(and, in a second install, as the edge's region), deployed from this laptop and from GitHub (OIDC, no stored secrets):

| | Measured |
|---|---|
| Adapters | `azure-openai`, `azure-content-safety`, `azure-key-vault`, `azure-blob` (write-once: a second write refused), `postgres` (the reader cannot write, the writer cannot delete) and `oidc` against Entra ID, all passed live |
| Apps' door | team keys read by their own app only; a team refused another team's model (403); an injection and a card number refused (rules), harmful content refused (Content Safety) |
| Eval gate | a candidate qualified, evidence stored write-once; the guardrail scorecard: every attack stopped, no false refusal; from GitHub as well |
| Region failover | the door's address moved to the second region in about 70 s (calls lost for about 108 s, one call every 2 s); fail-back lost no call |
| Database copy | failover and fail-back under load: no call lost, every record back in region 1 (2 min 42 s for the fail-back) |
| Upgrade lane | a good image: region 2 first, then region 1, no call lost (292 of 292); a broken image stopped at the first region, the door unchanged |
| Budgets | a team over its budget refused (422) and the alert sent |
| Agents (Entra ID) | an agent's token answered; unknown issuer, unlisted app, wrong audience and a person's token refused; the stop switch refused the agent in 0.3 s and let it back |
| Key desk | a member got their own key, an outsider refused, an agent's token refused, a second member's key their own |
| Dashboard | sign-in at Entra ID (multi-factor) through the proxy; all pages, the catalogue, the evidence and the usage read; a person outside the allowed group refused; a forged identity header from inside the network refused |
| Edge in another region | the edge (sign-in, key desk, issuers' keys, price check) in North Europe, the core in Sweden Central, peered: every check above passed across it |
| Your own keys | a fresh install on keys in your own vaults (`cmk_keys`): the database, its copy in North Europe (on that region's key) and the records and words accounts all encrypted with them; every app check passed on it |
| Data perimeter | `data_perimeter` on: the vaults and the storage accounts refused this laptop, the network's way to the internet denied (three public sites refused or timed out from inside), and every app check still passed inside |

Found by the live test and fixed before the release (each with a test): Entra tokens live 60 to 90 minutes (issuers of
kind `entra` now allow 90); people without a mailbox have no email claim (`email_claim`); the dashboard's proxy sent the
wrong host and trusted the wrong address; the edge's subnet blocked its own load balancer's probe; with `edge_region` the
edge could not resolve the dashboard; a fresh install with the key desk could not plan; a failed custom-domain delete
stopped a teardown, and so did an environment's certificate still in use; the vaults' firewall after a GitHub apply; with
your own keys the database and the storage were made before their key was granted; taking the second region away left the
database secrets on a name that no longer existed (the database is now always `db.<domain>`, on AWS too).

**Not tested live**: the GPU profile. The `door-gpu` image is built and published, not tested live on a GPU; the
classifiers' speed on a T4 was measured separately ([GUARDRAIL-FINDINGS](GUARDRAIL-FINDINGS.md#on-a-gpu)).

Not tested: the loss of a whole Google Cloud region, production sizes, sustained load, your own certificates, Shared VPC
and on-premises callers, embeddings with a real model, and the drift schedule (its job was run by hand).

