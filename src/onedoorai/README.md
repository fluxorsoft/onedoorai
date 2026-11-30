# onedoorai

One door to AI: the Python parts of [OneDoorAI](https://github.com/fluxorsoft/onedoorai), an open-source LLM gateway on
Google Cloud built on LiteLLM.

Formerly llm-gateway. 1.1.3: a refused streamed answer has its usage record; the Inspect plug-in tags every call of a
sample with its own id; settings schema 3 (governed evaluation), off unless the settings use it.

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
| `onedoorai gate` | The eval gate: a candidate's suites through the door, thresholds, write-once evidence, the summary approval needs, the bot PR (`onedoorai[inspect]`) |
| `onedoorai.evidence` | The evidence summary and suite digest that the settings rules check before a model is approved |

Apache 2.0. Not affiliated with BerriAI or Google.
