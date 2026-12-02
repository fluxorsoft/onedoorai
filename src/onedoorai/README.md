# onedoorai

One door to AI: the Python parts of [OneDoorAI](https://github.com/fluxorsoft/onedoorai), an open-source governed LLM
gateway and eval gate, built on LiteLLM and Inspect, that runs anywhere: Google Cloud or any Linux machine.

Formerly llm-gateway. 1.1.5: the open edition on one VM. It adds the open guardrail (rule check, Presidio
`onedoorai[presidio]`, and a prompt-injection classifier `onedoorai[classifier]`) on the `DoorGuardrail` bridge, the
`gemini` and `ollama` model providers, an `s3` evidence store (write-once), and the key store adapters (`secret-manager`,
`files`).

1.1.4: the read-only OneDoorAI dashboard (`onedoorai[dashboard]`); a PostgreSQL cost sink
(`onedoorai[postgres]`) and a files evidence store; keys that follow the team file (off by default); a guardrail that
cannot be asked refuses the call with 503 `guardrail_unavailable`; real token counts on refused streamed answers.

```bash
pip install onedoorai            # the command line
pip install "onedoorai[litellm]" # also the parts that run inside a LiteLLM proxy
pip install "onedoorai[inspect]" # the Inspect plug-in: each sample's id on every model call
```

| | |
|---|---|
| `onedoorai admin --url https://...` | A local door to the gateway's admin service: adds your Google identity, then open http://127.0.0.1:9000/ui/ |
| `onedoorai.adapters.guardrail.model_armor.FullArmor` | A Model Armor guardrail that reads every message and every answer, or refuses the call (also still at `onedoorai.litellm.armor`) |
| `onedoorai.litellm.guard` | The request filter that sees the raw request before LiteLLM does |
| `onedoorai.litellm.usage` | One usage record per call, never the words |
| `onedoorai.inspect` | The Inspect plug-in (loaded by Inspect; `INSPECT_REQUIRED_HOOKS=onedoorai/onedoorai_correlation`) and catalogue prices for Inspect |
| `onedoorai.core.adapters` | The adapter interface: model provider, guardrail, identity, cost sink and evidence store, found by entry points (`onedoorai.<kind>`); fail closed enforced by the core |
| `onedoorai.adapters` | The Google Cloud adapters: `vertex`, `model-armor`, `google` (ID tokens and IAP), `bigquery`, `gcs` (write-once evidence) |
| `onedoorai/scorecard` | The guardrail scorecard, an Inspect task (`inspect eval onedoorai/scorecard`): attacks stopped, false refusals, the filters that refused |
| `onedoorai gate` | The eval gate: a model's suites through the door, thresholds, write-once evidence, a summary for every outcome, the bot PR (`onedoorai[inspect]`) |
| `onedoorai retest` | The retirement re-test of a model's replacement (`replaced_by`): the bot PR's edits, the gate's subjects, the issue comment |
| `onedoorai.evidence` | The evidence summary, the evaluation configuration's digest and the states (approved, stale, rejected, pending) that the settings rules check |

Apache 2.0. Not affiliated with BerriAI or Google.
