"""The Gemini API (Google AI Studio's API, not Vertex AI): a model provider for the open edition, which has no Google
Cloud project. LiteLLM calls it as `gemini/<model>` with the platform's API key.

- One place: `global` (the Gemini API does not let a caller choose where a call runs). A team model's locations must be
  [global], and the team's residency must allow it.
- The key is a reference: `os.environ/GEMINI_API_KEY` in the row, read by the door from its environment (the open
  edition's Compose file fills it from the key store's file, never from settings).
- Prices from the catalogue (`price`, USD per million tokens), as for Vertex: given to LiteLLM for its cost figures and
  to evaluators as model facts. Without a price, LiteLLM's own price list is used.
- Use a paid-tier key for real data: on the free tier, Google may use what is sent to improve its products
  (docs/OPEN-EDITION.md).

The rows are the ones clouds/vm writes with Terraform (tests/test_providers.py and clouds/vm's tests check the same).
"""
from ...core.adapters import Deployment

KEY = "os.environ/GEMINI_API_KEY"


class Gemini:
    name = "gemini"
    cloud = None  # any cloud: an API on the internet, not a resource in the platform's cloud
    locations = ("global",)

    def __init__(self, catalogue=None):
        self.catalogue = catalogue or {}

    def _model(self, model):
        return (self.catalogue.get("models") or {}).get(model)

    def check(self, model, locations):
        entry = self._model(model)
        if entry is None:
            return [f"model '{model}' is not in the catalogue"]
        if entry.get("provider") != self.name:
            return [f"model '{model}' has provider '{entry.get('provider') or 'vertex'}', not {self.name}"]
        if not locations:
            return [f"model '{model}': no location"]
        return [f"model '{model}': the Gemini API runs in 'global' only, not '{l}'" for l in locations if l not in self.locations]

    def deployments(self, team, alias, model, locations):
        entry = self._model(model) or {}
        timeout = str(entry.get("timeout_seconds", 45))
        params = {"model": f"gemini/{model}", "api_key": KEY, "timeout": timeout, "stream_timeout": timeout}
        info = {"base_model": f"gemini/{model}"}
        price = self.price(model, "global")
        if price:
            params.update(input_cost_per_token=price[0], output_cost_per_token=price[1])
            info.update(input_cost_per_token=price[0], output_cost_per_token=price[1])
        for k, n in (("context_length", "max_input_tokens"), ("output_tokens", "max_output_tokens")):
            if entry.get(k):
                info[n] = entry[k]
        return [Deployment(model_name=f"{team}-{alias}", order=1, litellm_params=params, model_info=info)]

    def price(self, model, location):
        p = (self._model(model) or {}).get("price") or {}
        if p.get("input") is None or p.get("output") is None:
            return None
        return float(p["input"]) / 1e6, float(p["output"]) / 1e6
