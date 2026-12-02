# ollama (model provider)

Models on your own machines through Ollama, for the open edition. LiteLLM calls them as `ollama_chat/<model>` at
`OLLAMA_API_BASE` (the Compose file's `ollama` service). One place: `local`; no data leaves the machines you run.

- Code: `onedoorai.adapters.model_provider.ollama:Ollama`, registered as `ollama` in the `onedoorai.model_provider`
  entry-point group. Catalogue: `provider: ollama`, `locations: [local]`; cost 0, or a `price` you set so budgets count
  local calls too. Name the model without `:` (`ollama cp qwen3:0.6b qwen3-0.6b`): the name is part of evidence paths.
- The model's licence is yours to accept.
- Conformance tests: `tests/test_providers.py` (a pretend Ollama, called through LiteLLM's router where LiteLLM is
  installed), on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
