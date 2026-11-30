# The contract

What the Google Cloud part (`clouds/gcp`) and the LiteLLM part (`gateways/litellm`) provide, together, as the door. The
checks (`apps/check.py`) prove it on every deploy, and every call writes the usage record below.

Settings (`settings/`) and the rules that check them (`core/settings`) name no cloud and no gateway unless they must.

## 1. What an app sees

One address. Every request carries the team's key as `Authorization: Bearer <key>`.

| Path | Body | Answer |
|---|---|---|
| `POST /v1/chat/completions` | OpenAI chat format: text messages, the app's own functions as tools | OpenAI chat format, whole or streamed |
| `POST /v1/embeddings` | OpenAI embeddings format, text input | OpenAI embeddings format |
| `GET /v1/models` | none | The team's models only |
| `GET /v1/model/info` | none | Only where the platform turns it on (`MODEL_INFO_ON=1`, the apps' door only): the key's models and their facts for evaluators (section 9) |

The developers' door (docs/DEVELOPERS.md) adds `POST /v1/responses`, `POST /v1beta/models/{model}:streamGenerateContent`
(`?alt=sse` only) and `:generateContent`, and `GET /key/info` (the asking key's own spend). When tool servers are listed,
both doors add `POST /mcp` (JSON-RPC: `jsonrpc`, `id`, `method`, `params`).

Instead of a key, an agent may send a Google ID token for its own service account, with the door's address as audience.
`X-Task-Id` names a task; `X-Acting-For` carries the Google ID token of the person an agent acts for.

Anything else is `404`. Query strings, compressed bodies and fields outside the list are refused before the gateway sees
them.

## 2. Errors

| Code | Meaning | The message contains | An app should |
|---|---|---|---|
| 400 | a field or a shape that is not allowed | `not allowed` | fix the request |
| 400 | too long to be checked whole | `can be checked` | send less |
| 400 | refused by the safety check | `blocked`, then the guardrail and what matched (section 3) | show the reason; not retry |
| 401 | unknown or expired key | | check its key |
| 403 | a model the team may not use | | check the model name |
| 422 | the budget is spent | `budget` | stop |
| 429 | too fast, or an agent's task has made its `calls_per_task` | `calls_per_task` for the latter | wait and retry; or start a new task |
| 5xx | the door or a model is failing | | wait and retry |

The gateway may say more, but it always says at least these words, so that checks and apps can rely on them. A refused tool call
is a JSON-RPC error whose message starts `refused:`.

## 3. The safety rule

Every message the caller sends (all roles, tool calls and results, the tools and the response format), embeddings input, and
every answer (text, tool calls and reasoning, whole or streamed) is checked before it goes on. A request too long to be
checked whole is refused. If the check cannot run, or did not run fully, the call is refused.

A refusal names the guardrail and the filters that matched, or why the check did not count, in brackets after the
words `blocked by`; never the words that matched:

```
Content blocked by Model Armor (modelarmor: sdp, pi_and_jailbreak)
Response blocked by Model Armor (modelarmor: rai.dangerous)
Content blocked by Model Armor (modelarmor: a filter was not run)
```

Model Armor's filters are named `rai` (with its category, as `rai.dangerous`, `rai.harassment`, ...), `sdp`,
`pi_and_jailbreak`, `malicious_uris`, `csam` and `virus_scan`. An evaluation can count refusals by filter from these
names; an app should show the message and not parse more than the word `blocked`.

Proven by `gateways/litellm/gateway/tests/integration` for LiteLLM, against a pretend safety service, on every change.

## 4. What Google Cloud provides

| Part | Google Cloud (`clouds/gcp`) |
|---|---|
| Runs the gateway in two regions behind one private address, with failover | Cloud Run, cross-region internal load balancer |
| Keeps the gateway's database and its counters | Cloud SQL (PostgreSQL), Memorystore (Redis) |
| Keeps keys and secrets; one team secret per team, readable only by that team's app | Secret Manager |
| Gives each app an identity with no model access of its own | Service accounts |
| Lets the gateway, and nothing else, call models in each team's own account | A custom role with `aiplatform.endpoints.predict` |
| Reaches models and the safety service privately, with no route to the internet | Private Service Connect, Private Google Access |
| Runs the safety check | Model Armor |
| Stores the usage record | Cloud Logging, copied to BigQuery |
| Delivers without stored passwords | GitHub Actions with workload identity federation |

## 5. What the gateway (LiteLLM) provides

Models with places and failover; teams with models, budgets and limits; keys per team (made by the gateway, written by the
runner to the team's secret); the safety rule above; the usage record below; and an admin interface reachable only from
inside the network.

## 6. The usage record

One line per call, `message: "llm usage"`, field `llm_usage`. Never the question or the answer.

| Field | Since | Meaning |
|---|---|---|
| `schema` | 2 | the record's version |
| `cloud`, `gateway`, `door` | 2 | where it ran: the deployment's `GATEWAY_CLOUD` (`gcp` when not set; `local` in `local/compose.yaml`), `litellm`, and `apps` or `developers` |
| `task` | 2 | the task id from `X-Task-Id`, when given; never used for access |
| `agent`, `acting_for` | 2 | the agent that called, and the person it acted for (from a signed token only) |
| `tool`, `tool_server` | 2 | for a tool-server call: the tool and its server |
| `call_id`, `ok` | 1 | the call, and whether it succeeded |
| `team`, `key`, `name`, `model` | 1 | who, with which key, which of the team's models, which provider model |
| `project`, `location` | 1 | where the model ran and was billed |
| `input_tokens`, `output_tokens`, `cost_usd`, `seconds` | 1 | what it took |
| `error`, `error_code` | 1 | why it failed |
| `filters` | 2 (1.1.3) | for a guardrail's refusal: what the refusal named (the matched filters, such as `sdp` or `rai.dangerous`, or why the check did not count); otherwise null. Never the words |

A reader of version 1 ignores the newer fields.

A failed call has one record (`ok: false`), whole or streamed, including a call the provider refused (a 429 when it is
over its limit). A refusal by the safety check is recorded as before, and so is a streamed answer the safety check held and
refused (since 1.1.3): the model was called, so the record carries its tokens when the answer gave them.

A streamed failure's record has the same shape as a whole one's: the provider model, `0` (not null) for tokens, cost and
seconds that were not counted, and LiteLLM's name for the error (`RateLimitError`), not the provider's own.

## 7. What the filter tells the gateway

The request filter passes what it established to the gateway as `x-onedoor-task`, `x-onedoor-agent` and
`x-onedoor-acting-for` headers. Callers cannot set them: the filter drops every header it does not know. The usage record
reads them, on every path; no request body is changed.

Where the platform turns it on (`TASK_IN_SPEND_LOGS=1`), the filter also sets `x-litellm-spend-logs-metadata:
{"task": "<X-Task-Id>"}` when the caller sent a task id, so the id lands in LiteLLM's own spend logs too
(`metadata.spend_logs_metadata.task`). A caller's own `x-litellm-*` headers are still dropped; the body is not changed.

## 8. Settings versions

`settings/catalogue.yaml` may say `schema: N`. The gateway refuses settings newer than it reads, and names the version it
needs. Every field added since schema 1 has a default that equals the older behaviour, so older settings keep planning unchanged.

Schema 3 (since 1.1.3) adds governed evaluation. Every field is optional, and each needs `schema: 3`, so a gateway that
reads only schema 2 refuses them rather than ignoring them:

| Where | Field | Meaning |
|---|---|---|
| catalogue | `evals: {team, judge, suites}` | the eval team (a team file), its model that grades (`judge`, one of the eval team's models), and named suites: lists of `{task, thresholds: {scorer: minimum}, limit, exact_only}` |
| catalogue model | `status` | `candidate`, `approved` or `retiring`; not set = approved, as in schema 2 |
| catalogue model | `suites`, `replaced_by`, `price: {input, output}` (USD per million tokens), `context_length`, `output_tokens` | the suites it must pass; its replacement; facts for evaluators |
| team model | `suite` | the team's own suite for this model, run in addition to the model's suites |
| eval team | `eval_keys: {candidate, judge, redteam}` | each `{models: "*candidates" or [the team's models], budget_usd}`, made by the key step |
| catalogue | `adapters: {model_provider, guardrail, identity, cost_sink, evidence_store}` | the adapter of each kind, by name (`gcs`) or `{name, ...settings}`; a kind not named gets the Google Cloud adapter (`vertex`, `model-armor`, `google`, `bigquery`, `gcs`), as before. A name this release does not install is refused |

The rules a plan checks, each refusal naming its reason:

- A **candidate** model may be used only by the eval team, and is callable only by its candidate and red-team eval keys:
  never by a team, person or agent key.
- **The judge is never graded**: its model is not a candidate, no candidate of the eval team is on the judge's model,
  the judge's model names no suites, the judge key calls no candidate, and the candidate and red-team keys do not call
  the judge.
- **Never only string matching**: a suite entry whose thresholds name only `includes`, `match`, `exact` or `pattern`
  needs `exact_only: "<reason>"`.
- **Evidence before approval**: a model that says `status: approved` names its suites and has a summary
  `settings/evidence/<model>.json` that says pass for those suites as they are now (the suite digest); a team model with
  its own `suite` has `settings/evidence/teams/<team>/<model>.json` for its catalogue model and suite. The suite digest
  covers the suites and the judge (the judge alias and the catalogue model it uses): changing a suite, a threshold, the
  judge alias or the judge's model makes every summary stale, so approved models are tested again. The summary's format
  and the digest are defined in `src/onedoorai/evidence.py`. A model with no `status` needs no evidence.
- **Eval key names** are `<team>_<role>` (`evals_candidate`): `_` is never in a team's name, so the name means nothing
  else, and it is valid in LiteLLM's key alias pattern and the filter's characters. Each key's secret is
  `llm-eval-key-<role>` in the eval team's project, readable by the runner only.
- A `retiring` model still serves; every plan names the team models still on it, and its replacement.

## 9. Model facts for evaluators

Evaluation tools such as Inspect read `GET /v1/model/info` for each model's context window and prices, and record cost
from them. LiteLLM's own answer holds far more (providers' addresses, places, settings), so the door never passes it on.
Where the platform turns it on (`MODEL_INFO_ON=1`, the apps' door only; off by default), the filter passes the request to
LiteLLM, which lists only the calling key's models, and answers with each model's alias and these facts only:

`base_model`, `max_input_tokens`, `max_output_tokens`, `input_cost_per_token`, `output_cost_per_token`,
`cache_read_input_token_cost`, `cache_creation_input_token_cost`, `supports_reasoning`, `supports_function_calling`,
`supports_vision`, `supports_response_schema`, `mode`.

`base_model` is the operator's, or the provider's model id when it is a plain `<provider>/<model>` (never a path that
could hold a project or a place). Without a key the answer is `401`; a query string (`?litellm_model_id=`) is refused;
any other error is the status with `model facts are not available`. `/model/info`, `/key/info` and `/team/info` stay
closed.
