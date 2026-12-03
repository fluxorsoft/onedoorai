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
| 503 | the safety check could not be asked (the guardrail is unreachable, failing or too slow): the call is refused, never let through (since 1.1.4; 1.1.3 answered 500) | `blocked`, then the guardrail and `guardrail_unavailable` (section 3); the error's `type` is `guardrail_unavailable` | wait and retry later; an evaluator should not retry it at once |
| 503 | an agent signing in with an OIDC token, and its issuer's keys cannot be had (none fetched or published yet): refused, never let through (since 1.1.6) | `identity_unavailable` | wait and retry later |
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
Content blocked by Model Armor (modelarmor: guardrail_unavailable)
```

The last is the refusal when the guardrail could not be asked at all (unreachable, an error, no answer in time): it is
answered at once with `503` and the error type `guardrail_unavailable`, on questions, answers and streamed answers
alike, so it is told apart from a match (`400`) without parsing words; the call is still refused. A guardrail
adapter's own refusal names the adapter once (`Content blocked by model-armor (model-armor: ...)`; 1.1.3 named it twice
when the check failed).

Model Armor's filters are named `rai` (with its category, as `rai.dangerous`, `rai.harassment`, ...), `sdp`,
`pi_and_jailbreak`, `malicious_uris`, `csam` and `virus_scan`. An evaluation can count refusals by filter from these
names; an app should show the message and not parse more than the word `blocked`.

On the open edition (since 1.1.5) the guardrail is the open guardrail's layers ([GUARDRAILS](GUARDRAILS.md)), with the
same rule and the same shape: `Content blocked by rules (rules: card_number)`, `Content blocked by presidio (presidio:
CREDIT_CARD)`, `Content blocked by classifier (classifier: prompt_injection)`, and `503` with
`(<layer>: guardrail_unavailable)`. Filters: the rule check's `card_number`, `uk_bank_details`, `iban`, `uk_nino`,
`link_not_allowed`, `injection`; Presidio's entity names (`CREDIT_CARD`, `IBAN_CODE`, `UK_NINO`, `UK_BANK_ACCOUNT`,
`UK_SORT_CODE`); the classifier's `prompt_injection`. The prompt-injection classifier reads the caller's turns only and
checks requests only; where it is off, prompt injection is checked only by the rule check's phrase list, and every usage
record says `prompt_injection: "off"`.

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
| `schema` | 2 | the record's version: 3 since 1.1.6 (`cost_source`, `cost_basis` added; every version 2 field keeps its name, type and meaning) |
| `cloud`, `gateway`, `door` | 2 | where it ran: the deployment's `GATEWAY_CLOUD` (`gcp` when not set; `local` in `local/compose.yaml`), `litellm`, and `apps` or `developers` |
| `task` | 2 | the task id from `X-Task-Id`, when given; never used for access |
| `agent`, `acting_for` | 2 | the agent that called, and the person it acted for (from a signed token only) |
| `tool`, `tool_server` | 2 | for a tool-server call: the tool and its server |
| `call_id`, `ok` | 1 | the call, and whether it succeeded |
| `team`, `key`, `name`, `model` | 1 | who, with which key, which of the team's models, which provider model |
| `project`, `location` | 1 | where the model ran and was billed; for a `vllm` row (1.1.6), `location` is the catalogue's residency label |
| `input_tokens`, `output_tokens`, `cost_usd`, `seconds` | 1 | what it took |
| `cost_source` | 3 (1.1.6) | where `cost_usd` comes from: `provider` (the provider's published price, LiteLLM's price list, applied to the provider's reported tokens), `configured` (the catalogue's own token `price`; an Ollama or vLLM model with no price is `configured` at 0 with `cost_basis: "no price set"`), `derived` (a vLLM model's GPU-hour price divided by the operator's estimate of tokens per hour: an estimate, never a bill); null where no model was called (refused at the key or before the call) |
| `cost_basis` | 3 (1.1.6) | only when there is one: for `derived`, `{gpu_hour_usd, tokens_per_hour, estimated_on}`; or `"no price set"` |
| `error`, `error_code` | 1 | why it failed |
| `filters` | 2 (1.1.3) | for a guardrail's refusal: what the refusal named (the matched filters, such as `sdp` or `rai.dangerous`, or why the check did not count; on the open edition since 1.1.5 the open guardrail's, such as `card_number`, `CREDIT_CARD` or `prompt_injection`); otherwise null, and null for `guardrail_unavailable` (no filter ran). Never the words |
| `prompt_injection` | 2 (1.1.5) | only on the open edition's door: `off` when its prompt-injection classifier is off, else the classifier's model (`qwen3guard-gen`, `prompt-guard-2`). Not in the Google Cloud edition's records |
| `usage_known`, `usage_from`, `usage_estimate` | 2 (1.1.4) | only on the record of a streamed answer the guardrail refused: whether its tokens and cost are known, and from where: `provider` (the provider's own counts, thinking tokens included: the door asks for them with `stream_options.include_usage` on every streamed chat, and takes that chunk out of the answer of a caller who did not ask for it) or, only when no counts arrived, `tokenizer` with `usage_estimate: true` (counted from the held answer with LiteLLM's local tokenizer, after the refusal went: it cannot count what never reached the stream as words, such as a model's thinking); `usage_known: false` with zeros when neither could count them |

A reader of version 1 ignores the newer fields, and a reader of version 2 ignores the version 3 fields. In BigQuery the log
sink adds the new columns itself: the first record that carries one can reach Cloud Logging before BigQuery has the
column (the README's known issues); the BigQuery reader reads only the columns the table has. Postgres keeps the whole
record as jsonb.

Where the records go (since 1.1.4): the line on stdout, as always (Cloud Logging copies it to BigQuery on the Google
Cloud edition); and, where the deployment sets `COST_SINK` to another cost sink (`postgres`), also that sink, with the
same fields. The record itself is unchanged. A cost sink's reader (`query`, as the gate and the dashboard use it) gives
each record back with `_at`, the time it was written; `_at` is the reader's, not a field of the record. A cost sink may
also add the records up itself (`aggregate(kind, team=, since=, prefixes=)`, optional, since 1.1.4; `bigquery` and
`postgres` have it): `refusals` gives `{team, filter, calls}` for refused calls (a 503 `guardrail_unavailable` counts
under that name), and `by_task_prefix` gives `{prefix, calls, cost_usd, unknown, clouds}` per eval id (the task id's
first part), for the prefixes asked; since 1.1.5 `postgres` also has `prompt_injection`, `{team, value, calls}`. A sink
without it is read with `query` and added up by the reader, with the same results.

A call refused at the key (`401`, `403`: before LiteLLM sets the call up) keeps its `task`, `agent` and `acting_for` in
its record (since 1.1.4): the request filter's values are read from the request itself.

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
| catalogue | `evals: {team, judge, suites, changed, stale_days}` | the eval team (a team file), its model that grades (`judge`, one of the eval team's models), named suites (lists of `{task, thresholds: {scorer or metric: minimum, <name>_max: maximum}, limit, args, exact_only}`), the date the evaluation configuration last changed (`"YYYY-MM-DD"`) and how long a stale model keeps serving, and a rejected one after its failed re-test (days, default 14) |
| catalogue model | `status` | `candidate`, `approved` or `retiring`; not set = approved, as in schema 2 |
| catalogue model | `suites`, `replaced_by`, `price: {input, output}` (USD per million tokens), `context_length`, `output_tokens`, `stale_until` | the suites it must pass; its replacement; facts for evaluators; its own deadline when stale, and when rejected if later than its grace period (`"YYYY-MM-DD"`) |
| team model | `suite`, `stale_until` | the team's own suite for this model, run in addition to the model's suites (untested on an alias that keeps its model: a warning, it serves; moved to another model: a pass for the configuration after the move first); its deadline when stale (when rejected: if later than its grace period) |
| eval team | `eval_keys: {candidate, retest, judge, redteam}` | each `{models: "*candidates", "*approved" or [the team's models], budget_usd}`, made by the key step |
| catalogue | `adapters: {model_provider, guardrail, identity, cost_sink, evidence_store}` | the adapter of each kind, by name (`gcs`) or `{name, ...settings}`; a kind not named gets the Google Cloud adapter (`vertex`, `model-armor`, `google`, `bigquery`, `gcs`), as before. A name this release does not install is refused |

At any schema (since 1.1.4), off by default:

| Where | Field | Meaning |
|---|---|---|
| catalogue | `keys_follow_team: true` | the key step keeps every existing team, person and agent key's model list in step with the team file: a model given to the team (say, by an approval) is added, one taken away is removed. Never a candidate, never a withdrawn model, never an empty list (a key the team file leaves with no model to call is left as it is); an agent key keeps its metadata. Not set or `false`: a key keeps the models it was made with, as since 1.1 (only withdrawn models leave it and come back) |

The rules a plan checks, each refusal naming its reason:

- A **candidate** model may be used only by the eval team, and is callable only by its candidate and red-team eval keys:
  never by a team, person or agent key.
- **The candidate key calls candidates only, the retest key approved models only** (`"*approved"`: the eval team's
  models on approved models, the judge's own left out). The keys' model lists in LiteLLM keep them apart, so the gate
  cannot test an approved model with the candidate key, nor a candidate with the retest key.
- **The judge is never graded**: its model is not a candidate, no candidate of the eval team is on the judge's model,
  the judge's model names no suites, the judge key calls no candidate, and the candidate and red-team keys do not call
  the judge.
- **Never only string matching**: a suite entry whose thresholds name only `includes`, `match`, `exact` or `pattern`
  needs `exact_only: "<reason>"`.
- **Evidence before approval**: a model that says `status: approved` names its suites and has a passed summary for its
  evaluation configuration as it is now; a team model with its own `suite` likewise, for its catalogue model. A model
  with no `status` needs no evidence. Summaries are added, never written over: `settings/evidence/<model>/<UTC
  timestamp>.json` and `settings/evidence/teams/<team>/<alias>/<UTC timestamp>.json`; the plan reads the newest
  **verdict** (passed or failed) for the current configuration. A summary that says error, incomplete or cancelled is
  kept as a record, and neither approves nor rejects: a problem with the run is never a quality failure.
- **The evaluation configuration** (the suite digest) covers the suites (tasks, thresholds, limits, arguments), the task
  and sample files in the settings folder, the judge (its alias and the catalogue model it uses), the provider model the
  catalogue model resolves to, and the guardrail the eval team's calls pass (the adapter and the eval team's `safety`
  rule set). A pass for an older configuration never approves a changed one.
- **States** (the settings output `evals`, per model and team model, with `deadline` and `served`): `approved`;
  `stale` (it passed before, not for the configuration as it is now: its suites, the judge or its provider model
  changed); `rejected` (the newest verdict for the configuration as it is now is failed); `pending` (never passed; a
  candidate is pending or rejected).
- **Stale and rejected models keep serving until their deadline**, and every plan warns. A stale model's deadline is its
  own `stale_until`, else `evals.changed` plus `evals.stale_days` (check `stale_models`). A stale model with neither is
  refused, with the reason (the plan needs a date in the settings, so it gives the same answer wherever it runs). A
  rejected model that passed before (a failed re-test) has its own grace period: `evals.stale_days` from the failed
  summary's timestamp (its file name), or its `stale_until` if that is later; every plan warns loudly (check
  `rejected_models`), naming the model, the team models on it, the day the re-test failed and the deadline. After a
  deadline the plan still succeeds, but that model's team models leave the deployments and the keys: the settings output
  `withdrawn` (`{team: [model names]}`) lists them, the eval keys leave them out, and the key step takes them off the
  team, person and agent keys' model lists (noted in the key's metadata `withdrawn`, and given back when they are served
  again), so a caller is refused by its key. No key is ever left with an empty model list (LiteLLM reads it as every
  model): a key whose every model is withdrawn is left as it is, an eval key with none is deleted, and a new key with no
  model to call is not made. Every other team and model deploys. A passed summary for the configuration as it is now
  makes it approved again. A model that never passed is refused as before.
- **A change that makes evidence stale writes its date**: with `base_dir`, a change to an approved model's suites, the
  judge, or a model's provider model (and to a team model's own suite) must set `evals.changed`, or move it to another
  date, in the same change; the plan refuses it otherwise ("set evals.changed to today's date"). Without `base_dir` the
  rule above (a stale model needs a deadline) is the safety net.
- **No team adopts a stale or rejected model**: with `base_dir` (the settings before the change; the onboarding
  repository's plan passes the pull request's base), a team model on such a model that the base did not have is refused.
- The summary's format, the states and the digest are defined in `src/onedoorai/evidence.py`:

  ```json
  {"format": 1, "subject": "gemini-3.5-flash", "evaluation_type": "qualification", "trigger": "new_model",
   "run_id": "20261215T100000Z-...", "status": "passed", "failure_category": null, "why": null,
   "model": "gemini-3.5-flash", "provider_model": "vertex/gemini-3.5-flash",
   "judge": {"alias": "evals-judge", "model": "gemini-3.1-flash-lite"}, "suite_digest": "sha256:...",
   "previous_summary": null, "evidence": "gs://<bucket>/evidence/gemini-3.5-flash/<run id>/evidence.json",
   "evidence_sha256": "...", "logs": [{"uri": "gs://.../x.eval", "sha256": "..."}],
   "when": "2026-12-15T10:00:00+00:00", "gateway_version": "1.1.3"}
  ```

  `evaluation_type` is `qualification` (not approved before) or `retest`; `trigger` is `new_model`, `suite_changed`,
  `judge_changed`, `model_version_changed`, `manual_revalidation` or `scheduled` (a run on a schedule: the Monday
  scorecard); `status` is `passed`, `failed` (with
  `failure_category: quality_threshold`), `error`, `incomplete` or `cancelled` (with `why`); `previous_summary` is the
  subject's newest summary before this one (`{path, sha256}`).
- **Eval key names** are `<team>_<role>` (`evals_candidate`, `evals_retest`): `_` is never in a team's name, so the name means nothing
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

## 10. The dashboard's API

Since 1.1.4, where the dashboard runs ([DASHBOARD](DASHBOARD.md)): JSON over `GET` only, behind the same sign-in as its
pages, at `/api/catalogue`, `/api/models/<name>`, `/api/runs`, `/api/runs/<eval id>`, `/api/approvals`,
`/api/guardrails`, `/api/guardrails/<team>`, `/api/quality-per-pound`, `/api/retirements`,
`/api/samples/<eval id>/<sample uuid>`, `/api/evidence/<store folder>`, `/api/adapters`, and `/healthz` without sign-in.
Nothing can be written through it. Answers may gain fields; a reader ignores the ones it does not know. The evidence it
shows is the evidence JSON and the summaries as stored (section 8), unchanged.
