# The open edition: OneDoorAI on one VM

OneDoorAI on one Linux machine with Docker Compose: on premises, or a VM on any cloud. No cloud account is needed. It is
protected from the first call and uses the same settings files and rules as the Google Cloud, AWS and Azure editions:

- **the door**: the request filter and LiteLLM, with the [open guardrail](GUARDRAILS.md) on every question and answer,
  streamed answers held;
- team keys, budgets and limits;
- usage records in PostgreSQL;
- the eval gate with Inspect, and write-once evidence in S3-compatible storage (SeaweedFS on the VM, or Cloudflare R2);
- the read-only dashboard behind OIDC sign-in.

Models: Gemini through the Gemini API, local models through Ollama, and your own vLLM server.

- [What runs](#what-runs)
- [Before you start](#before-you-start)
- [Set it up](#set-it-up)
- [Teams and keys](#teams-and-keys)
- [The jobs](#the-jobs)
- [Models](#models)
- [The GPU profile](#the-gpu-profile)
- [Security](#security)
- [What it costs](#what-it-costs)
- [Upgrades and backups](#upgrades-and-backups)

## What runs

`open/compose.yaml`:

| Service | Image | What it does | Port (127.0.0.1 only) |
|---|---|---|---|
| `door` (profile `standard`) | `ghcr.io/fluxorsoft/onedoorai/door` | the door apps call; rule check and Presidio | 4001 |
| `door-classifier` (profile `classifier`) | `.../door-classifier` | the same, plus the prompt-injection classifier on the CPU | 4001 |
| `door-gpu` (profile `gpu`) | `.../door-gpu` | the same, classifier on an NVIDIA GPU (built and published, not tested live on a GPU) | 4001 |
| `door-developer` (profile `developer`, 1.1.6) | `.../door` | the developers' door: coding tools with a person's own key ([DEVELOPERS](DEVELOPERS.md)); the master key is refused (403) | 4003 |
| `door-admin` | `.../door` | LiteLLM's admin API, for the jobs only | 4000 |
| `postgres` | PostgreSQL 16 | LiteLLM's database, and the usage records (the `usage` database, the cost sink's two roles) | none |
| `seaweedfs` | SeaweedFS 4.56 | write-once evidence (S3 on 8333, inside the Compose network) | none |
| `ollama` (profile `ollama`) | Ollama | local models | none |
| `runner` (profile `jobs`) | `.../runner-open` | the jobs, run with `docker compose run --rm runner ...` | none |
| `dashboard`, `dashboard-signin` (profile `dashboard`) | `.../dashboard`, oauth2-proxy 7.7.1 | the dashboard, behind OIDC sign-in | 4002 |
| `words` (profile `words`, 1.1.9) | `.../door` | ships the kept words of the teams that chose it into their own buckets ([below](#keeping-the-words)) | none |

Exactly one door for apps runs (the developers' door can run beside it). Choose it, and the other profiles, with `COMPOSE_PROFILES` in `open/.env`
(`standard,ollama` by default).

To switch doors (for example `standard` to `classifier`), remove the running door before you start the new one: both
listen on 4001, and `docker compose up -d` does not stop a service whose profile you took out, so the new door cannot
bind its port.

```bash
docker compose stop door door-classifier door-gpu && docker compose rm -f door door-classifier door-gpu
sudo sed -i 's/^COMPOSE_PROFILES=standard/COMPOSE_PROFILES=classifier/' .env      # or edit .env
docker compose up -d
```

How settings become the door's config, with the same rules as the Google Cloud edition (`core/settings`):

- `clouds/vm` is a Terraform root that only writes files: `generated/door/config.yaml` (the models and the guardrail),
  `generated/runner/teams.json` and `generated/runner/wanted.json`.
- It refuses settings the VM cannot serve, and lists every reason:
  - a team without `cloud: vm`;
  - a Vertex AI model;
  - an agent with a Google identity (on the VM agents sign in by OIDC: [IDENTITY](IDENTITY.md));
  - the Google Cloud adapters.

## Before you start

- A Linux VM with Docker Engine and the Compose plugin, Terraform 1.11 or later, and Git. Size:
  - the standard door with Ollama and a small model: 4 vCPU and 16 GB of memory;
  - the classifier on the CPU: about 3 GB more memory, and seconds per call;
  - disk: 30 GB, or 40 GB with the classifier image.
- A settings repository (a copy of `settings/open-example`). Every team says `cloud: vm`, and the catalogue chooses the
  open adapters:

  ```yaml
  schema: 3
  adapters: {guardrail: rules, cost_sink: postgres, evidence_store: s3, key_store: files}
  ```
- For Gemini: a Gemini API key on a **paid tier**. On the free tier, Google may use what is sent to improve its
  products, so never send real data with a free key.
- For the dashboard: an OIDC client (any OIDC provider) and a DNS name with TLS in front of port 4002.

## Set it up

```bash
sudo mkdir -p /opt/onedoorai /opt/settings-repo && sudo chown "$USER": /opt/onedoorai /opt/settings-repo
git clone https://github.com/fluxorsoft/onedoorai /opt/onedoorai && cd /opt/onedoorai/open
sudo ./setup.sh                                   # .env, secrets/ and keys/ with random values, never printed
# the Gemini API key into the key store: docs/KEY-STORE.md#the-platforms-own-keys
# in .env: ONEDOORAI_REPO=/opt/settings-repo and ONEDOORAI_SETTINGS=settings (your settings repository and its folder)
terraform -chdir=../clouds/vm init && terraform -chdir=../clouds/vm apply -var settings_dir=/opt/settings-repo/settings
docker compose up -d                              # PostgreSQL, SeaweedFS, the admin service, the door, Ollama
docker compose exec ollama ollama pull qwen3:0.6b && docker compose exec ollama ollama cp qwen3:0.6b qwen3-0.6b
```

The first line makes the two folders yours: cloned with `sudo`, they would be root's, and git refuses to work in a
repository another user owns ("dubious ownership"). Clone your settings repository into `/opt/settings-repo` the same way.

**The door starts only when every key the catalogue names is stored.** A hosted-model row (Gemini) with no key in the
key store keeps the door and the admin service restarting; that is on purpose (a door never starts half-configured).
Store the key, or take the row out, and they start.

Then:

1. Make the evidence bucket with Object Lock, and check that it is write-once ([EVIDENCE-S3](EVIDENCE-S3.md)).
2. Make the teams and keys (next section).
3. Call the door at `http://127.0.0.1:4001/v1` with a team's key, as on Google Cloud ([CONTRACT](CONTRACT.md)).

**Links are refused until you allow their hosts.** A new install refuses every link, in questions and in answers
(`Content blocked by rules (rules: link_not_allowed)`), because `URL_ALLOW` is empty. Add the hosts your teams may
name, comma-separated and exact (`docs.example.com` does not allow `www.example.com`), to `open/.env`, then start the
door again:

```bash
echo 'URL_ALLOW=docs.example.com,www.example.com' | sudo tee -a .env > /dev/null
docker compose up -d                              # the door starts again with the new list
```

## Teams and keys

```bash
docker compose run --rm runner keys --teams /srv/generated/runner/teams.json --wanted /srv/generated/runner/wanted.json            # what would change (exit 2)
docker compose run --rm runner keys --teams /srv/generated/runner/teams.json --wanted /srv/generated/runner/wanted.json --apply    # make it so
```

The teams are made or updated in LiteLLM with their models, monthly budget and limits. The same fields are set by
Terraform on Google Cloud. A team that is not in the settings is reported, never deleted. Keys are made, kept, rotated
and deleted as the settings say, and their values written only to the files key store ([KEY-STORE](KEY-STORE.md)).
After a settings change: stop the doors, `terraform -chdir=clouds/vm apply`, start them, then the key step. The doors
read the config only at start (`docker compose up -d` alone does not restart them: the config is a mounted file, and
Compose only recreates a container whose own settings changed). Stop them first because the apply replaces the
generated files (delete, then write): a door restarting in that moment finds the file missing. Since 1.1.7 such a door
stops with "bind source path does not exist" and starts on its next restart; before 1.1.7 Docker put an empty directory
where the file was, and the apply then failed.

```bash
docker compose stop door-admin door door-classifier door-gpu door-developer keydesk     # whichever you run
terraform -chdir=../clouds/vm apply -var settings_dir=/opt/settings-repo/settings
docker compose up -d                          # the doors (and the key desk, which reads its members at start)
```

## The jobs

Every job is one `docker compose run --rm runner <job>`:

| Job | Command | When |
|---|---|---|
| Teams and keys | `keys --teams ... --wanted ... --apply` | after every settings change, and daily (keys expire) |
| Budget levels | `budgets` | daily or hourly: one line per team (`ok`, `80`, `100`) |
| Admin record | `audit` | daily: what LiteLLM is set to, write-once in the evidence store (`evidence/audit/` in the bucket), chained day to day |
| Eval gate | `gate --aliases candidates` (or `--base <ref>`) | when the settings change: evidence in the store, summaries with `--summaries` |
| Retirement re-test | `retest plan --settings /srv/repo/<settings>` | when a model is retiring |
| Kept words (1.1.9) | `words keep --spec /srv/generated/words/words.json --apply` | daily: each capture team's bucket made, objects older than its `capture.days` deleted |

With a judge on the machine's processor, run the gate with `--max-connections 1` and short judge instructions
([EVALUATING](EVALUATING.md#a-judge-on-a-cpu)).

`open/systemd/` has an example timer that runs the daily jobs:

```bash
sudo cp open/systemd/onedoorai-jobs.* /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now onedoorai-jobs.timer
```

Their lines go to the journal (`journalctl -u onedoorai-jobs`): alert on `"level": "100"` and on a failed unit.

## Keeping the words

By default the door keeps no words: the usage record has tokens and cost, never a question or an answer. A team may
choose to keep its words (`capture:` in its team file, approved in the catalogue's `capture.approved_teams`), as on
Google Cloud, AWS and Azure:

```yaml
capture: {days: 30, readers: ["user:lead@example.com"]}
```

Then on the VM:

- The door writes one line per question and per answer of that team to `open/words/` (closed to every other user of the
  VM), never to its console: the Docker log is readable by anyone in the docker group.
- The `words` service moves them every 10 seconds into the team's own bucket `words-<team>` on SeaweedFS, written once.
  Its S3 identity may only write to those buckets: it cannot read or list anything. (SeaweedFS's write permission
  also allows a delete there, so the shipper could delete a team's words, never read them; it runs the door's own
  image beside the door, which sees every word anyway.)
- The daily job `words keep` deletes them after `capture.days`. A words bucket no longer in the settings is reported,
  never deleted: delete it by hand once its words may go.
- Each named reader gets an S3 identity that may read and list the buckets of the teams that name it, nothing else.

To turn it on, after the settings change:

```bash
terraform -chdir=../clouds/vm apply -var settings_dir=$PWD/../settings/current   # writes generated/words/words.json
sudo ./setup.sh                    # 1.1.9 upgrade: the words folder and the shipper's key (never overwrites)
sudo ./words-access.sh             # the identities, the buckets; restarts seaweedfs
# add words to COMPOSE_PROFILES in .env, then
docker compose up -d
```

Run `words-access.sh` again after every change to a team's `capture:`. Each reader's keys are in
`secrets/words-readers/<reader>.json`: hand that file to that reader only. A reader reads one day of their team's words
with it:

```bash
docker compose run --rm -v "$PWD/secrets/words-readers/user-lead-example-com.json:/srv/key.json:ro" runner \
  words read --key /srv/key.json --team support --day 2026-12-20
```

## Models

| Provider | Catalogue | Row | Notes |
|---|---|---|---|
| `gemini` | `provider: gemini`, `locations: [global]`, a `price` | `gemini/<model>`, key `os.environ/GEMINI_API_KEY` | the door reads the key from the key store at start |
| `ollama` | `provider: ollama`, `locations: [local]`, a `price` if you want local calls counted | `ollama_chat/<model>` at `OLLAMA_API_BASE` | no data leaves your machines; the model's licence is yours to accept; name it without `:` |
| `vllm` (1.1.6) | `provider: vllm`, `endpoint`, `licence`, a `price` (configured or derived) | `hosted_vllm/<served name>` at `<endpoint>/v1` | your own vLLM; example Compose file and the rules in [OWN-MODELS](OWN-MODELS.md) |

The example uses `qwen3-0.6b` (Qwen3 0.6B, Apache-2.0), a small model that runs on a CPU. Failover works as on Google
Cloud: a team model's `fallback` is another of its models (the example's `support-chat` falls back to its local model).

A key keeps the list of models its team had when the key was made. When you give a team a new model, or a fallback, set
`keys_follow_team: true` in the catalogue (off by default) so the key step adds it to the team's existing keys, or rotate
the keys: otherwise the old keys get 403 on the new model and a fallback to it fails ([OPERATIONS](OPERATIONS.md)).

## The GPU profile

`COMPOSE_PROFILES=gpu,...` runs `door-gpu`. That is the classifier with torch 2.14.1 built for CUDA 13.0, on one NVIDIA GPU
reserved through Compose's `deploy.resources.reservations.devices`.

- **The host needs** the NVIDIA driver, version 580 or newer (CUDA 13), and the NVIDIA Container Toolkit.
- **Built and published, not tested live on a GPU.** The `door-gpu` image is built and published with each release,
  but no release test has run it on a GPU. The classifier's speed on a T4 was measured separately (next point).
- **Speed**: the classifier measured on GPU: Qwen3Guard-Gen-0.6B took 359 ms a check at the median (529 ms at p95) on
  one NVIDIA T4, against about 4 seconds on a laptop CPU; full table in
  [GUARDRAIL-FINDINGS](GUARDRAIL-FINDINGS.md#on-a-gpu).
- **Cost**: a machine with an NVIDIA T4 costs roughly £250 to £350 a month when always on, by cloud and region. Check
  your provider's current prices.

On a CPU, choose `classifier` (slow, every call checked) or `standard` (prompt injection not checked, and said so in
every record and on the dashboard).

`DOOR_LAYERS_IN_ORDER=1` in `open/.env` (1.1.6, off by default; then `docker compose up -d`) runs the rule check and Presidio first and the
classifier only when they pass: a request they refuse costs no classifier call. The verdicts are the same either way;
only the time to a refusal and the classifier's load change.

## Security

- **Ports.** Every port is published on 127.0.0.1 only. Put your own TLS proxy (Caddy, nginx, a cloud load balancer) in
  front of the door (4001) and the dashboard's sign-in (4002); never publish 4000.
- **Secrets.** These live in `open/.env` (0600), `open/secrets/` (0700) and `open/keys/` (0700, user 65532). None is in
  the Compose file, the images or the generated files. Encrypt the disk and back these up.
- **Signed images.** The door images are signed (verify with cosign 3 or newer): `cosign verify ghcr.io/fluxorsoft/onedoorai/door:1.1.8
  --certificate-identity-regexp '^https://github.com/fluxorsoft/onedoorai/' --certificate-oidc-issuer
  https://token.actions.githubusercontent.com`.
- **Usage records.** The door's database role may only insert usage records, and the dashboard's may only read them.
- **Evidence.** The dashboard has its own evidence key, which may only read and list. `setup.sh` makes two SeaweedFS
  identities in `secrets/seaweedfs-s3.json`: the runner's (`evidence-access-key`, `evidence-secret-key`: Read, Write,
  List, Admin) and the dashboard's (`dashboard-evidence-access-key`, `dashboard-evidence-secret-key`: Read and List).
  With R2 or another hosted store, put a read-only token in the dashboard's two files (R2: an API token with "Object
  Read only", for the evidence bucket only) and the read and write token in the runner's ([EVIDENCE-S3](EVIDENCE-S3.md)).
- **The key desk** (profile `keydesk`) has a third S3 identity (`keydesk-evidence-*`) that may only write its audit
  objects, is on its own network with the evidence store only, and reads the members folder read-only
  ([KEY-STORE](KEY-STORE.md#open-edition)).
- **Nothing at start-up.** Presidio's spaCy model and the classifier's model are in the images, so nothing is
  downloaded when the door starts. The door's outbound calls are the model providers in the catalogue (the Gemini API,
  Ollama, your vLLM) and, with agents by OIDC, the identity provider's discovery and keys.

## Behind a corporate proxy

Off by default (1.1.6). Where calls out go through a proxy, or TLS inspection re-signs them with a corporate CA, name the
overlay `open/compose.corporate.yaml` in `open/.env`:

```sh
COMPOSE_FILE=compose.yaml:compose.corporate.yaml
CA_BUNDLE=/etc/onedoorai/ca-bundle.pem
HTTPS_PROXY=http://proxy.corp.example.com:3128
HTTP_PROXY=http://proxy.corp.example.com:3128
# NO_PROXY=localhost,127.0.0.1,postgres,seaweedfs,door,...   the default lists the stack's own services
```

- **The bundle replaces the default roots.** Put your corporate CA and the public roots in one PEM file:
  `cat /etc/ssl/certs/ca-certificates.crt corp-ca.pem | sudo tee /etc/onedoorai/ca-bundle.pem`. Every container that
  calls out (the doors, the admin service, the runner, the key desk, the dashboard and its sign-in) gets it read-only
  as `SSL_CERT_FILE` and `REQUESTS_CA_BUNDLE`. LiteLLM, httpx, Python's urllib, Inspect's model client and oauth2-proxy
  read them; a test per client checks that each connects with the bundle and refuses a certificate without it.
- **The proxy** carries the model providers' calls (Gemini), the identity provider's discovery and keys, and S3 (R2 or
  another hosted store). Add a vLLM server or an identity provider inside your network to `NO_PROXY`.
- Without `CA_BUNDLE` set, Compose stops with a message naming it: the overlay never runs with an empty bundle.

## What it costs

| Item | Cost (list prices, check them) |
|---|---|
| The VM | one machine; for example 4 vCPU and 16 GB is about $0.15 an hour on Google Cloud's e2-standard-4 |
| Gemini API | the Gemini API's per-token price for your models |
| Ollama | the VM only |
| SeaweedFS | the VM's disk |
| Cloudflare R2 (instead) | free to 10 GB a month, no egress charge |
| Presidio and the rule check | about 0.4 GB of memory, 12 ms a check |
| The classifier on a CPU | about 3 GB of memory, seconds a call |

## Upgrades and backups

- **Upgrades.** Back up first (below). Pull the new release's images (in `open/compose.yaml`, OneDoorAI's own images are
  pinned by version tag and the third-party images by digest), stop the doors, apply `clouds/vm` again, then
  `docker compose up -d` (the new image tags recreate the doors, so they read the new config) and the key step. LiteLLM's database schema is migrated by the admin service on start.
- **When PostgreSQL is down** the doors keep answering (a database never fails a call), but the usage records of those
  calls are not written and are not retried when it returns: the door logs `llm cost sink failed` and keeps the record's
  line in its own log. Plan database restarts for a quiet moment.
- **Back up**:
  - the PostgreSQL volume (`pg_dump` the `litellm` and `usage` databases);
  - `open/.env`, `open/secrets/` and `open/keys/`;
  - the SeaweedFS volume, or use R2 with a bucket lock instead.
