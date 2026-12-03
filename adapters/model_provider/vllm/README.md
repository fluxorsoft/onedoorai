# vllm (model provider)

A model you serve yourself on vLLM, on any cloud or on your own hardware. LiteLLM calls it as
`hosted_vllm/<served_name>` at the catalogue's `endpoint` (vLLM's OpenAI-compatible server; the row's `api_base` is
`<endpoint>/v1`). OneDoorAI never hosts vLLM: you own the hardware, vLLM, the weights, capacity and performance;
OneDoorAI owns the endpoint's settings, the authentication to it, routing, the guardrail, usage and cost.

- Code: `onedoorai.adapters.model_provider.vllm:Vllm`, registered as `vllm` in the `onedoorai.model_provider`
  entry-point group. Catalogue: `provider: vllm`, `endpoint`, `served_name` (the catalogue name when left out),
  `locations` (a free label such as `[on-prem-eu]`, recorded in each usage record), `licence` (required: an SPDX id or
  `other:<name>`), `key_env` (optional, `VLLM_API_KEY` or `VLLM_API_KEY_<NAME>`), `price`.
- Price: `{input, output}` per million tokens (usage records say `cost_source: configured`), or
  `{gpu_hour_usd, tokens_per_hour, estimated_on, basis}` (`cost_source: derived`: an estimate, never a bill). No price:
  cost 0 and `cost_basis: no price set`.
- The model's licence is yours to accept; it is in each row's `model_info` and in the gate's evidence.
- Health: no call on the request path (the router's retries, cooldown and fallbacks); `onedoorai doctor` asks
  `GET <endpoint>/v1/models`.
- How to run it: [docs/OWN-MODELS.md](../../../docs/OWN-MODELS.md).
- Conformance tests: `tests/test_providers.py` (a pretend vLLM, called through LiteLLM's router where LiteLLM is
  installed), on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
