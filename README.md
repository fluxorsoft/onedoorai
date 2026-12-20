# OneDoorAI: a governed LLM gateway and eval gate, built on LiteLLM and Inspect, that runs anywhere

One private address that every team in an organisation uses to call language models. A central team decides, per
team, which models and locations are allowed, what it may spend, which guardrails check every question and answer, and
what happens when a location is down. Rules are files in Git; Terraform builds it, GitHub Actions delivers it without
stored keys, and checks prove it after every deploy. New models pass an eval gate before any team can use them.

It runs [LiteLLM](https://github.com/BerriAI/litellm) as the door and [Inspect](https://inspect.aisi.org.uk/) for the
eval gate. This project is not affiliated with BerriAI or the UK AI Security Institute.

**Four editions, one set of settings files.** The same door, rules, keys, usage records, dashboard and eval gate on
Google Cloud, AWS, Azure, or any Linux machine with Docker:

| | [Google Cloud](clouds/gcp/README.md) | [AWS](clouds/aws/README.md) | [Azure](clouds/azure/README.md) | [Open edition](docs/OPEN-EDITION.md) |
|---|---|---|---|---|
| Where the door runs | Cloud Run, two regions | ECS on Fargate | Container Apps | Docker Compose on one VM, anywhere |
| Models | Vertex AI, Gemini API | Amazon Bedrock | Azure OpenAI | Gemini API, Ollama, vLLM |
| Guardrails | Model Armor; open guards | Bedrock Guardrails; open guards | Azure AI Content Safety; open guards | open guards: rules, Presidio, a classifier |
| Keys | Secret Manager | Secrets Manager | Key Vault | files on the VM |
| Usage records | BigQuery | PostgreSQL | PostgreSQL | PostgreSQL |
| Evidence (write-once) | Cloud Storage | S3 Object Lock | Blob immutability | SeaweedFS (S3) |
| Failover | two regions, built in | `second_region` | `second_region` | the VM's own |
| Deploys | GitHub Actions, workload identity federation | GitHub Actions, an IAM role | GitHub Actions, a managed identity | `setup.sh`, Terraform (`clouds/vm`) and Docker Compose on the VM |
| Since | 1.0.0 | 1.1.8 | 1.1.9 | 1.1.5 |

No internet route for the door on any cloud: models, guardrails, keys and storage are reached through private
endpoints. Nothing lags between editions unless a cloud cannot do it; each edition's guide says how it is built and
what it costs.

- [The editions](#the-editions)
- [What you get](#what-you-get)
- [Adapters and their levels](#adapters-and-their-levels)
- [New in 1.1.9: the Azure edition](#new-in-119-the-azure-edition)
- [One address, many teams](#one-address-many-teams)
- [How a request is checked](#how-a-request-is-checked)
- [Try it on your machine](#try-it-on-your-machine)
- [Add a team](#add-a-team)
- [Call it from an app](#call-it-from-an-app)
- [When something is down](#when-something-is-down)
- [How OneDoorAI is released, and how your repository deploys it](#how-onedoorai-is-released-and-how-your-repository-deploys-it)
- [Security model](#security-model)
- [What was tested](#what-was-tested)
- [Container images and the Python package](#container-images-and-the-python-package)
- [Licences](#licences)

## The editions

### Google Cloud

Two regions behind one private name and a cross-region internal load balancer; each team's model calls run in, and are
billed to, the team's own project. Guide: [clouds/gcp/README.md](clouds/gcp/README.md).

![OneDoorAI on Google Cloud](docs/images/1-architecture.png)

### AWS

ECS on Fargate in private subnets behind an internal load balancer, Amazon Bedrock through the door's own role, Bedrock
Guardrails made by the platform. Guide: [clouds/aws/README.md](clouds/aws/README.md).

![OneDoorAI on AWS](docs/images/17-aws-edition.png)

### Azure

Container Apps in an internal environment, Azure OpenAI through private endpoints and the door's managed identity (no
API key anywhere), Azure AI Content Safety when chosen; what must reach the internet (the dashboard's sign-in, the key
desk) runs in a separate edge environment, in another region if you like. Guide:
[clouds/azure/README.md](clouds/azure/README.md).

![OneDoorAI on Azure](docs/images/18-azure-edition.png)

### The open edition

One Linux machine with Docker Compose: on premises, or a VM on any cloud. No cloud account needed; protected from the
first call by the open guardrail. Guide: [docs/OPEN-EDITION.md](docs/OPEN-EDITION.md).

![The open edition](docs/images/19-open-edition.png)

## What you get

- **One address for every team**, inside your network, with failover where the edition has two regions.
- **Rules as files.** A model catalogue, and one file per team: models and locations, residency, budget, limits, key
  life. A plan that breaks a rule stops and lists every reason.
- **A guardrail on every message and every answer**, streamed or not: the cloud's own (Model Armor, Bedrock Guardrails,
  Azure AI Content Safety) or the open guards, or both. When a check cannot run, the call is refused.
- **No way round it.** A request filter in front of LiteLLM, only the inference paths, no internet route, and apps
  with no model access of their own.
- **Keys for apps, agents and people.** A key per team, kept in the cloud's secret store; agents sign in with their own
  OIDC identity; people get their own key from the key desk by signing in, for coding tools at the developers' door.
- **Cost by team**, in LiteLLM and in the usage records, without storing prompts or answers (unless a team is approved
  to keep its words, for a set number of days, readable by named people only).
- **An eval gate.** A candidate model is scored with Inspect against the team's suites and the guardrail scorecard, the
  evidence kept write-once, before the catalogue may approve it.
- **A read-only dashboard** behind your own sign-in: the catalogue, gate runs, approvals, guardrails and quality per
  pound.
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

## New in 1.1.9: the Azure edition

The same governed door on Azure: [clouds/azure/README.md](clouds/azure/README.md). Also for every edition: Entra ID
tokens accepted for up to 90 minutes (`kind: entra`), the dashboard's sign-in claim (`email_claim`), and the open
edition keeps words as the clouds do. Additions only: a deployment upgraded to 1.1.9 with the same settings behaves as
before. What each release added: [docs/RELEASES.md](docs/RELEASES.md).

## One address, many teams

Both example apps call **the same URL, the same path and the same request**. The key decides everything else.

![Many teams](docs/images/2-many-teams.png)

| | Orders team | Support team |
|---|---|---|
| Address | `https://llm.internal.example.com` | the same |
| Request | `POST /v1/chat/completions` | the same |
| Key | in the cloud's secret store, readable only by its own app | the same, its own |
| Models | `orders-fast`, `orders-backup` | `support-chat` |
| Residency | `eu` only | `eu`, then `global` (approved in the catalogue) |
| When `eu` is down | another model in `eu`, then an error | the same model in `global` |
| Budget and limits | its own | its own |
| Where calls are billed | Google Cloud: the team's own project; AWS and Azure: the platform's account or subscription, cost recorded by team | the same |

An app that calls the model service directly with its own identity is refused. A team's key cannot name another team's
model. Who may do what, identity by identity, is in each edition's guide.

## How a request is checked

![Request](docs/images/4-request.png)

**Why a filter in front of LiteLLM.** LiteLLM before 1.111.0 accepts `vertex_project` and `vertex_location` in a
request. Without the filter, one team's key was served from another team's project, and from the `us` location. The
filter ([guard.py](src/onedoorai/litellm/guard.py)) sees the raw request, allows only known paths, fields and headers, and
passes on a rebuilt body. A LiteLLM hook cannot do this: LiteLLM has already changed the body when the hook sees it.

**The guardrail sees everything.** Every message (system, developer, user, assistant, tool), tool calls, the app's
tools and the answer, text and reasoning, as one. The call is refused when the guardrail cannot be reached, did not run,
or skipped a check. Each edition's guardrail and its limits: [Model Armor](clouds/gcp/README.md#model-armor),
[Bedrock Guardrails](clouds/aws/README.md#bedrock-guardrails),
[Azure AI Content Safety](clouds/azure/README.md#azure-ai-content-safety), [the open guards](docs/GUARDRAILS.md).

**What a request may hold.** Text, and the app's own functions as tools. Pictures, sound and files are refused, as Model
Armor is shown text here; so are the provider's tools (web search, opening an address, running code), which act from the
provider's side, where this network's walls do not reach.

**Streaming.** Because the whole answer is checked, a streamed answer arrives at once, after the check. That is the
price of checking answers: text already sent cannot be taken back.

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

Add `settings/<yours>/teams/<team>.yaml` and open a pull request. The same file on every edition; `cloud:` says which:

```yaml
cloud: azure                    # gcp, aws, azure or vm
owner: support-leads@example.com
residency: eu
models:
  chat:                         # the app calls it support-chat
    model: gpt-4.1-mini         # from the catalogue
    locations: [swedencentral]  # tried in this order
budget_monthly_usd: 10
limits: {rpm: 60, tpm: 100000}
keys: [1]
key_days: 30
```

On Google Cloud a team also names its own project (`project:`), its app's service account and, when the project does
not reach the gateway yet, a network ([clouds/gcp/README.md](clouds/gcp/README.md)).

The plan stops, and lists every reason, when: the model is not in the catalogue or is past its review date; a location is
not offered or is outside the residency; the residency is not approved for the team; the budget, limits or key life are
missing or too high. To remove a team, delete its file: its key and secret go.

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
| 400 `Content blocked by <guardrail>` | show the reason; not retry |
| 503 the guardrail could not check | wait and retry: nothing is let through unchecked |
| 401, 403 | check its key and model name; not retry |
| 422 `budget_exceeded` | stop: the month's budget is spent |
| 429 | wait and retry |
| 5xx | wait and retry |
| an error inside a stream | treat the answer as incomplete |

Set the app's time limit above the failover time: the sum of `timeout_seconds` for the locations it may try.

The two example apps ([apps/app.py](apps/app.py)), each in its own team:

| Order reader (team orders) | Support chat (team support) |
|---|---|
| ![Order reader](docs/images/ui-app-orders.png) | ![Blocked prompt](docs/images/ui-app-blocked.png) |

## When something is down

Measured on real deployments:

| | Google Cloud | AWS | Azure |
|---|---|---|---|
| A region's door stops | traffic moved to the other region and back; 1 of 379 calls failed | the name moved to the second region; about 4 minutes of calls failed | the name moved in about 70 seconds; about 2 minutes of calls failed |
| The database fails over | promoted copy in about 6 minutes, brought home in about 6 | promoted copy in 5 minutes, brought home in 4, no call failed | promoted copy in under 2 minutes, no call failed; brought home in 3, 1 of 300 calls failed |
| A release that is not ready | never gets traffic; the old one keeps serving | the same | the same |

The first call to a dead model location waits for `timeout_seconds`, then the location rests for two minutes, and the
next is tried. While the only database is down, keys cannot be checked and calls are refused. Each edition's guide has
the details and its alerts.

## How OneDoorAI is released, and how your repository deploys it

OneDoorAI is built and tested in a private repository. Only the release commit and its tag go to this one, and only
this repository publishes: the images to GHCR (signed, with an SBOM), the package to PyPI (trusted publishing, no
token), and the reusable workflows your onboarding repository calls at the tag.

![How a OneDoorAI release is made](docs/images/14-releasing.png)

Your settings live in your own repository, made from [onboarding/](onboarding/). Changes are pull requests checked
offline by `plan.yml`; a merge runs `deploy.yml` in your GitHub environment `gateway`, which signs in to
your cloud without a stored key (GitHub's OIDC token exchanged for a short-lived token of the deployer: workload
identity federation on Google Cloud, an IAM role on AWS, a managed identity's federated credential on Azure); `evals.yml` runs the eval gate after it; four Monday jobs keep the release, keys, models and guardrail
scorecard current.

![The onboarding repository's workflows](docs/images/15-onboarding-workflows.png)

![deploy.yml: what each action runs](docs/images/16-deploy-actions.png)

## Security model

- **No internet route** for the door: the cloud's services through private endpoints (on the open edition, the VM's
  firewall). A compromised dependency has nowhere to send anything.
- **The door's identity may call models and do nothing else** with them; apps hold no model access of their own.
- **Keys are never in Terraform state or plans**: made by LiteLLM or in memory, written only to the secret store by the
  key step; database passwords are sent with write-only arguments.
- **The images** are verified (cosign, keyless), pinned by digest, run as a non-root user, and hold only LiteLLM's open
  source parts.
- **The salt key must never change**: it encrypts what LiteLLM keeps in the database.
- **A guardrail lowers the risk of a trick; it does not remove it.** Give apps and their tools only what they need.
- **GitHub Actions** can deploy. Its identity is accepted only from one repository's `gateway` environment (protect it
  with reviewers), or, on a plan without environments, only from `main`.

Report a fault privately through GitHub's security advisories. Each edition's guide lists its own points.

## What was tested

Every release is tested live on each edition it changes, on real cloud services, before it is published; the adapter
table above says what passed for this release. 1.1.9: the Azure edition end to end (the door, models, guardrails, keys,
records, the eval gate from GitHub, failover, database failover and failback under load, the upgrade lane, budgets,
agents and people by Entra ID, the dashboard); the AWS edition in 1.1.8; the open edition on a VM in 1.1.7. What each
test measured, and what was found and fixed: [docs/TESTED.md](docs/TESTED.md) and each edition's guide.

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
cosign verify ghcr.io/fluxorsoft/onedoorai/gateway:1.1.9 \
  --certificate-identity-regexp '^https://github.com/fluxorsoft/onedoorai/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

The Python parts are on PyPI as [onedoorai](https://pypi.org/project/onedoorai/) (`pip install onedoorai`;
`onedoorai[litellm]` for the parts that run inside a LiteLLM proxy): `onedoorai admin`, `key`, `spend`, `rotate`, `models`.
Since 1.1.4: `onedoorai[dashboard]` (`onedoorai dashboard`), `onedoorai[postgres]` (the PostgreSQL cost sink),
`onedoorai[gcp]` (the Google identity adapter's libraries). Since 1.1.5: `onedoorai[presidio]` and `onedoorai[classifier]`
(the open guardrail's layers). Since 1.1.6: `onedoorai[oidc]` (the OIDC identity adapter) and `onedoorai[login]`
(`onedoorai login` with the operating system's keychain).

Cloud Run, ECS and Container Apps pull from the cloud's own registry: the deploy copies the images by digest into
Artifact Registry, ECR or Azure Container Registry, or builds its own.

## Licences

This repository is [Apache 2.0](LICENSE). LiteLLM is MIT, except its `enterprise` folder, whose licence does not allow
production use or distribution without an agreement with BerriAI. The gateway does not use it, so
[the image](gateways/litellm/gateway/Dockerfile) leaves it out. The runner image includes Terraform (Business Source License 1.1).
"LiteLLM" is BerriAI's name, used here to say what this runs.
