# gemini (model provider)

The Gemini API (Google AI Studio's API, not Vertex AI), for the open edition: no Google Cloud project, one API key.
LiteLLM calls it as `gemini/<model>`; the row names the key by reference (`os.environ/GEMINI_API_KEY`), which the door
reads from its environment (the open edition's Compose file fills it from the key store). One place: `global`.

- Code: `onedoorai.adapters.model_provider.gemini:Gemini`, registered as `gemini` in the `onedoorai.model_provider`
  entry-point group. Catalogue: `provider: gemini`, `locations: [global]`, a `price` (USD per million tokens) for
  LiteLLM's cost figures (without one, LiteLLM's own price list).
- Use a paid-tier key for real data: on the free tier Google may use what is sent to improve its products.
- Conformance tests: `tests/test_providers.py` (a pretend Gemini API, called through LiteLLM's router where LiteLLM is
  installed), on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
