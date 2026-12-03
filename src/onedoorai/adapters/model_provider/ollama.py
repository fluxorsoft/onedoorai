"""Ollama: models on the platform's own machine (or a machine beside it), for the open edition. LiteLLM calls it as
`ollama_chat/<model>` at the address in OLLAMA_API_BASE (the Compose file's `ollama` service: http://ollama:11434).

- One place: `local` (the call never leaves the machines the operator runs). A team model's locations must be [local].
- The catalogue's name is the Ollama model's name. It must not contain ':' (the name is part of evidence paths): copy a
  tagged model to a plain name first, for example `ollama cp qwen3:0.6b qwen3-0.6b`.
- Cost: 0 (the machine is the cost), or the catalogue's `price` when the operator sets one (USD per million tokens), so
  budgets can count local calls too.
- The model's licence is the operator's to accept; no data leaves the machine.

The rows are the ones clouds/vm writes with Terraform (tests/test_providers.py and clouds/vm's tests check the same).
"""
from ...core.adapters import Deployment

BASE = "os.environ/OLLAMA_API_BASE"


class Ollama:
    name = "ollama"
    cloud = None  # any cloud: wherever the operator runs it
    locations = ("local",)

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
        reasons = []
        if ":" in model:
            reasons.append(f"model '{model}': name it without ':' (ollama cp {model} {model.replace(':', '-')})")
        if not locations:
            return reasons + [f"model '{model}': no location"]
        return reasons + [f"model '{model}': Ollama runs in 'local' only, not '{l}'" for l in locations if l not in self.locations]

    def deployments(self, team, alias, model, locations):
        entry = self._model(model) or {}
        timeout = str(entry.get("timeout_seconds", 120))
        inp, out = self.price(model, "local")
        params = {"model": f"ollama_chat/{model}", "api_base": BASE, "timeout": timeout, "stream_timeout": timeout,
                  "input_cost_per_token": inp, "output_cost_per_token": out}
        info = {"base_model": f"ollama_chat/{model}", "input_cost_per_token": inp, "output_cost_per_token": out}
        if not (self._model(model) or {}).get("price"):
            info["cost_basis"] = "no price set"  # 1.1.6 (D8): cost_source configured, at 0
        for k, n in (("context_length", "max_input_tokens"), ("output_tokens", "max_output_tokens")):
            if entry.get(k):
                info[n] = entry[k]
        return [Deployment(model_name=f"{team}-{alias}", order=1, litellm_params=params, model_info=info)]

    def price(self, model, location):
        p = (self._model(model) or {}).get("price") or {}
        if p.get("input") is None or p.get("output") is None:
            return 0.0, 0.0
        return float(p["input"]) / 1e6, float(p["output"]) / 1e6
