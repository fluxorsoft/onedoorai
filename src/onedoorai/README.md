# onedoorai

One door to AI: the Python parts of [OneDoorAI](https://github.com/fluxorsoft/onedoorai), an open-source LLM gateway on
Google Cloud built on LiteLLM.

Formerly llm-gateway. 1.1.2: a usage record for every failed call, streamed or whole; refusals name the filters that
matched; model facts for evaluators and the task id in LiteLLM's spend logs, both off by default.

```bash
pip install onedoorai            # the command line
pip install "onedoorai[litellm]" # also the parts that run inside a LiteLLM proxy
```

| | |
|---|---|
| `onedoorai admin --url https://...` | A local door to the gateway's admin service: adds your Google identity, then open http://127.0.0.1:9000/ui/ |
| `onedoorai.litellm.armor.FullArmor` | A Model Armor guardrail that reads every message and every answer, or refuses the call |
| `onedoorai.litellm.guard` | The request filter that sees the raw request before LiteLLM does |
| `onedoorai.litellm.usage` | One usage record per call, never the words |

Apache 2.0. Not affiliated with BerriAI or Google.
