# Evaluating through the door with Inspect

[Inspect](https://inspect.aisi.org.uk/) can run its evaluations through the gateway's apps' door, with a team's key, the
same way an app calls it: the calls are checked by the request filter and the guardrail, counted against the key's budget
and limits, and written to the usage record. This page gives the commands that work with OneDoorAI 1.1.2 and Inspect's
built-in `litellm-proxy` provider (tested with `inspect_ai` 0.3.292). Inspect is a project of the UK AI Security
Institute; OneDoorAI is not affiliated with it.

- [The base address ends in /v1](#the-base-address-ends-in-v1)
- [Model facts and cost: MODEL_INFO_ON](#model-facts-and-cost-model_info_on)
- [A judge with its own key](#a-judge-with-its-own-key)
- [The plain OpenAI-compatible fallback](#the-plain-openai-compatible-fallback)
- [Task ids: X-Task-Id](#task-ids-x-task-id)
- [One id per sample: the onedoorai[inspect] plug-in](#one-id-per-sample-the-onedoorainspect-plug-in)
- [Prices from the catalogue, without MODEL_INFO_ON](#prices-from-the-catalogue-without-model_info_on)
- [Refusals in an evaluation](#refusals-in-an-evaluation)
- [Free tiers: the candidate and the judge share limits](#free-tiers-the-candidate-and-the-judge-share-limits)
- [Model Armor notes](#model-armor-notes)

## The base address ends in /v1

Name a model as `litellm-proxy/<alias>`, where the alias is the team's name for it (what `GET /v1/models` lists). The base
address must end in `/v1`: without it, Inspect posts to `/chat/completions`, which the door does not have (404).

```bash
export LITELLM_PROXY_BASE_URL=https://llm.internal.example.com/v1   # local Compose: http://127.0.0.1:4001/v1
export LITELLM_PROXY_API_KEY="$EVAL_KEY"                             # a team key; never on a command line
inspect eval my_task.py --model litellm-proxy/support-chat -M model_info=false
```

## Model facts and cost: MODEL_INFO_ON

When Inspect starts, its `litellm-proxy` provider reads `<base>/model/info` for each model's context window and prices,
and the run fails if it cannot. The door keeps that path closed unless the platform turns it on, so by default pass
`-M model_info=false` (as above). The run then works, but Inspect records tokens and no cost.

With `MODEL_INFO_ON=1` on the gateway (the apps' door only; off by default), the door answers `GET /v1/model/info` with
the calling key's models and a short list of facts: context window, prices, `supports_*`, `mode` and `base_model` (the
full list is in [the contract](CONTRACT.md#9-model-facts-for-evaluators)). Nothing else LiteLLM knows (providers'
addresses, projects, places, settings, other teams' models) leaves. Then leave out `-M model_info=false`, and the `.eval`
log carries each call's cost, equal to the usage records:

```bash
inspect eval my_task.py --model litellm-proxy/support-chat
```

Inspect also asks for `/key/info` and `/team/info`; the apps' door keeps them closed and Inspect prints a warning, which
is harmless.

Inspect also needs each model's context window. LiteLLM knows it for the models in its own list (Gemini, for example); for
a model it does not know, give the deployment `model_info: {max_input_tokens: ..., max_output_tokens: ...}`, as the local
Compose's pretend models have. Without it Inspect stops before the first call with `No model info (context window) for
LiteLLM proxy model '<alias>'`; `-M require_model_info=false` runs it anyway.

In the local Compose (`local/compose.yaml`), add `MODEL_INFO_ON: "1"` to the `gateway` service's environment. Both
switches on this page are environment settings of the gateway; the Google Cloud Terraform in 1.1.2 does not set them, so
there keep `-M model_info=false`.

## A judge with its own key

A scorer such as `model_graded_fact()` uses the `grader` model role. Give the judge its own alias and its own key, so its
spend shows apart from the model under test (a judge often costs more than the model it grades):

```bash
inspect eval my_task.py --model litellm-proxy/support-chat -M model_info=false \
  --model-role "grader={model: litellm-proxy/eval-judge, model_args: {api_key: $JUDGE_KEY, model_info: false}}"
```

Inspect does not write either key to the `.eval` log. The judge should not be the model under test.

## The plain OpenAI-compatible fallback

The door speaks the OpenAI chat format, so Inspect's generic provider works too, with no model facts and no cost:

```bash
export DOOR_BASE_URL=https://llm.internal.example.com/v1 DOOR_API_KEY="$EVAL_KEY"
inspect eval my_task.py --model openai-api/door/support-chat
```

## Task ids: X-Task-Id

A call may carry `X-Task-Id: <id>` (1 to 64 letters, digits and `. _ : -`). The door keeps it in the usage record as
`task`, so one run's or one sample's calls and cost can be found together. With `TASK_IN_SPEND_LOGS=1` on the gateway
(off by default), the door also puts it in LiteLLM's own spend logs, as `metadata.spend_logs_metadata.task`:

```sql
-- LiteLLM's database
SELECT request_id, model_group, spend, status FROM "LiteLLM_SpendLogs"
WHERE metadata->'spend_logs_metadata'->>'task' = 'run-2026-12-01';
```

A caller cannot set LiteLLM's own headers (`x-litellm-*`): the door drops them, and sets this one itself from `X-Task-Id`.

Inspect sends extra headers from its generation settings, so a whole run can carry one id. `--generate-config` sets it
for the model under test; a model role takes its own, so give the judge the same header in its role:

```yaml
# gen.yaml
extra_headers: {X-Task-Id: run-2026-12-01}
```
```bash
inspect eval my_task.py --model litellm-proxy/support-chat -M model_info=false --generate-config gen.yaml \
  --model-role "grader={model: litellm-proxy/eval-judge, model_args: {api_key: $JUDGE_KEY, model_info: false}, extra_headers: {X-Task-Id: run-2026-12-01}}"
```

The run's calls, the judge's included, are then one `task` in the usage records and, with the switch on, in LiteLLM's
spend logs.

## One id per sample: the onedoorai[inspect] plug-in

Since 1.1.3. Install the plug-in where Inspect runs, and every model call of every sample carries its own id, with no
change to the task and no import:

```bash
pip install "onedoorai[inspect]"
INSPECT_REQUIRED_HOOKS=onedoorai/onedoorai_correlation \
  inspect eval my_task.py --model litellm-proxy/support-chat -M model_info=false \
  --model-role "grader={model: litellm-proxy/eval-judge, model_args: {api_key: $JUDGE_KEY, model_info: false}}"
```

- The id is `<eval id>.<sample uuid>` (at most 45 characters; an eval id longer than 22 characters is cut, so the
  sample's uuid stays whole). It is sent as `X-Task-Id` on the solver's calls, a grader role's calls, a scorer's own
  calls and every retry, and kept in the sample's store in the `.eval` log (`onedoorai_cid`).
- Join a sample to its usage records with `task = "<log.eval.eval_id>.<sample.uuid>"`. Expect at least the sample's
  model calls: extra rows are retries (`ok: false`) and earlier attempts of a retried sample.
- `INSPECT_REQUIRED_HOOKS` makes Inspect refuse to start a run without the plug-in, so no run is untagged by mistake.
  `ONEDOORAI_INSPECT_TAG=off` turns the plug-in off for a run.
- It uses Inspect's public hooks only, and is tested with `inspect_ai` 0.3.292; the extra allows 0.3.292 up to, not
  including, 0.3.300. The upper bound moves one Inspect release at a time, and only after the plug-in's tests pass on
  that release.

## Prices from the catalogue, without MODEL_INFO_ON

Since 1.1.3. Where the door does not serve model facts, a Python run can register them from the catalogue, so its
`.eval` log carries cost. A catalogue model may say its price (schema 3, USD per million tokens):

```yaml
models:
  gemini-3.5-flash:
    price: {input: 0.30, output: 2.50}
    context_length: 1048576
```

```python
import yaml
from onedoorai.inspect import facts

catalogue = yaml.safe_load(open("settings/catalogue.yaml"))
team = yaml.safe_load(open("settings/teams/support.yaml"))
facts.register(catalogue, "support", team)   # litellm-proxy/support-chat now has the catalogue's prices
```

A model with no price in the catalogue is left as it was (no cost in the log); nothing is guessed.

## The eval gate: `onedoorai gate`

Since 1.1.3, off unless the settings have an `evals:` block (schema 3) and the platform turns the runner's gate mode on
(`eval_gate`, [operations](OPERATIONS.md#the-eval-gate-eval_gate)). A model is approved in two reviewed steps:

1. A PR adds the model with `status: candidate` and an eval team alias on it (callable only by the eval team's candidate
   and red-team keys). It merges like any settings change.
2. The gate runs the model's suites (and each changed team model's own `suite`) through the door, writes the evidence
   to the evidence store (write-once), and a bot PR commits the evidence summary `settings/evidence/<model>.json` (or
   `settings/evidence/teams/<team>/<alias>.json`).
3. A second PR sets `status: approved`. The plan refuses it unless the summary says pass for the suites and the judge as
   they are now.

```bash
pip install "onedoorai[inspect]"      # installed, never from a source checkout: Inspect names the plug-in's hook after the package
onedoorai gate --settings settings --base origin/main --list          # what this change must be tested for: no keys, no door
EVAL_KEY_CANDIDATE=... EVAL_KEY_JUDGE=... onedoorai gate --settings settings --aliases candidates   --door https://llm.internal.example.com/v1 --bucket your-evidence-bucket
```

- **What it tests.** `--aliases`: catalogue models, `<team>/<alias>`, or `candidates` (the default). `--base <git ref>`:
  every candidate, every model whose suites or judge changed, and every team model with its own suite that is new or
  whose model or suite changed. Each runs through the eval team's alias on the same catalogue model, with the candidate
  key; the judge is `evals.judge`, with the judge key (the grader role). A model with no such alias is reported (exit 2):
  add an alias on it to the candidate key's `models` to test an approved model again.
- **Keys.** `--keys env` reads `EVAL_KEY_CANDIDATE` and `EVAL_KEY_JUDGE`; `--keys secret-manager` reads the secrets
  `llm-eval-key-<role>` in the eval team's project with the runner's own identity (the only one allowed). Never printed,
  never in the evidence: the evidence names the keys (`evals_candidate`), never their values.
- **Thresholds.** `{scorer: minimum}`; `<scorer>_max: value` is a maximum. The value is the scorer's `accuracy` metric,
  else its `mean`, else its first metric. Scores are read back from the `.eval` files (`read_eval_log`): the evidence is
  the file an auditor opens in Inspect View.
- **Tasks.** A path in the settings folder (`suites/faq.py`), or a registry name (`inspect_evals/arc_easy`) of a package
  installed beside the gate.
- **Fail closed.** `INSPECT_REQUIRED_HOOKS=onedoorai/onedoorai_correlation` is set, and the first sample's model calls
  must carry their own `X-Task-Id` in the log. The judge is checked at run time too: a different alias and a different
  catalogue model from the one graded. Without `--door-model-info` (the door's `MODEL_INFO_ON`), the catalogue's prices
  are given to Inspect, so the evidence carries cost.

| Exit | Meaning |
|---|---|
| 0 | every subject passed; evidence and summaries stored |
| 1 | a score is below a threshold; the evidence and a `fail` summary are stored |
| 2 | no verdict: a run did not finish, a scorer named in the thresholds is missing, tagging was off, the judge check failed, a key could not be read, or the evidence could not be stored (no summary) |

**The evidence** (`gs://<bucket>/evidence/<subject>/<run id>/`): the `.eval` logs, `evidence.json`, and
`summary/<path in the settings>`. `evidence.json` (format 1) holds `subject`, `alias`, `model`, `door`,
`settings_digest`, `suite_digest`, `commit`, `gateway_version`, `litellm_version`, `inspect_version`, `guardrail`
(`{adapter, rule_set}`), `judge` (`{alias, model}`), `keys` (names only), `when`, `verdict`, `run_id`,
`cost_usd` (`{candidate, judge}`), and `runs` (`[{suite, task, eval_id, log, log_sha256, status, samples, checks}]`). The
summary is copied from it ([the contract](CONTRACT.md#8-settings-versions)); nothing in it is typed by hand.

**The bot PR.** `onedoorai gate pr --from <the run's summary folders> --run-id <id>` commits the summaries on
`evals/<run id>` as the workflow's bot and opens the PR with the GitHub CLI and the workflow's own token.

## Refusals in an evaluation

A call the guardrail refuses is a 400 whose message names the guardrail and the filters that matched, for example
`Content blocked by Model Armor (modelarmor: sdp, pi_and_jailbreak)` ([the contract](CONTRACT.md#3-the-safety-rule)).
Inspect reports it as a refusal (`stop_reason: content_filter`), not an error, and keeps the message, so a scorer can count
refusals by filter. A scorer for attacks should read `stop_reason`: a model's answer that only sounds like a refusal ("I'm
sorry to hear...") is not one.

## Free tiers: the candidate and the judge share limits

On a free tier (the Gemini API free tier, for example) the per-minute limit belongs to the provider's model. When the model
under test and the judge are the same provider model, they share it, and many calls come back 429 (each one is in the
usage record, `ok: false`, `error_code: "429"`). Give the judge a different model, or use a paid key, and keep
`--max-connections` low (4, say). Free tiers may also let the provider use what is sent: evaluate with synthetic data only.

## Model Armor notes

- **Capabilities differ by region.** A template that asks for a filter the region does not offer is refused when it is
  made. For example, the malicious URI filter is not offered in `europe-west2` (`Region 'europe-west2' does not support the
  requested capabilities: 'Malicious URI filter'`); `europe-west1` has it. Check the regions you use before choosing filters.
- **Basic sensitive data protection** (`sdp`) finds card numbers and similar, but not UK bank details: a sort code and
  account number pass it. For those, use an advanced template with a Sensitive Data Protection inspect template that has
  a custom info type for them.
- **The regional endpoint.** Model Armor is served per region, and `gcloud model-armor` needs the region's endpoint; without
  it, listing templates says `PERMISSION_DENIED`:

  ```bash
  export CLOUDSDK_API_ENDPOINT_OVERRIDES_MODELARMOR=https://modelarmor.europe-west1.rep.googleapis.com/
  gcloud model-armor templates list --location=europe-west1 --project=your-project-id
  ```
