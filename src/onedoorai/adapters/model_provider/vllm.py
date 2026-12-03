"""vLLM: a model the customer serves on their own vLLM (1.1.6, D7). LiteLLM calls it as `hosted_vllm/<served_name>` at
the catalogue's `endpoint` (vLLM's OpenAI-compatible server; the row's api_base is `<endpoint>/v1`).

OneDoorAI owns the endpoint's configuration, the authentication to it, routing, the guardrail, usage and cost. The
customer owns the hardware, vLLM, the weights, capacity and performance. OneDoorAI never hosts vLLM.

Catalogue fields, for this provider only:
  endpoint      the server's address, https:// (http:// only for a private address, docs/OWN-MODELS.md)
  served_name   the name vLLM serves the model as (--served-model-name); the catalogue name when left out
  locations     a free residency label (for example [on-prem-eu]), recorded in each usage record's location
  licence       required: an SPDX id (Apache-2.0) or other:<name>; it is in the row's model_info and the gate's evidence
  key_env       optional: VLLM_API_KEY or VLLM_API_KEY_<NAME>, read from the key store (<NAME>_SECRET) when vLLM was
                started with --api-key
  price         {input, output} USD per million tokens (configured), or {gpu_hour_usd, tokens_per_hour, estimated_on,
                basis} (derived: one blended price per token, gpu_hour_usd / tokens_per_hour: an ESTIMATE, never a bill)
  timeout_seconds  default 120

No health call in the request path: the router's retries, cooldown and fallbacks handle a dead endpoint, and
`onedoorai doctor` asks GET <endpoint>/v1/models.
"""
import re

from ...core.adapters import Deployment

KEY_ENV = re.compile(r"^VLLM_API_KEY(_[A-Z0-9]+)?$")
LICENCE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9.+-]*|other:[^\s].*)$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def derived_price(price):
    """(USD per token, cost_basis) for a {gpu_hour_usd, tokens_per_hour, estimated_on} price, else None."""
    if not isinstance(price, dict) or price.get("gpu_hour_usd") is None:
        return None
    per_token = float(price["gpu_hour_usd"]) / float(price["tokens_per_hour"])
    basis = {"gpu_hour_usd": float(price["gpu_hour_usd"]), "tokens_per_hour": float(price["tokens_per_hour"]),
             "estimated_on": str(price["estimated_on"])}
    return per_token, basis


class Vllm:
    name = "vllm"
    cloud = None  # any cloud: wherever the customer runs vLLM
    locations = None  # a free label: the catalogue's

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
        endpoint = str(entry.get("endpoint") or "")
        if not re.match(r"^https?://[^/\s]+", endpoint):
            reasons.append(f"model '{model}': endpoint is vLLM's address, https://host[:port]")
        if not LICENCE.match(str(entry.get("licence") or "")):
            reasons.append(f"model '{model}': licence is required (an SPDX id such as Apache-2.0, or other:<name>)")
        if entry.get("key_env") is not None and not KEY_ENV.match(str(entry["key_env"])):
            reasons.append(f"model '{model}': key_env is VLLM_API_KEY or VLLM_API_KEY_<NAME>")
        price = entry.get("price")
        if isinstance(price, dict) and "gpu_hour_usd" in price:
            if not DATE.match(str(price.get("estimated_on") or "")):
                reasons.append(f"model '{model}': a derived price needs estimated_on (YYYY-MM-DD): it is an estimate")
            if not str(price.get("basis") or "").strip():
                reasons.append(f"model '{model}': a derived price needs basis (how tokens_per_hour was estimated)")
            try:
                if float(price["gpu_hour_usd"]) < 0 or float(price.get("tokens_per_hour") or 0) <= 0:
                    raise ValueError
            except (TypeError, ValueError):
                reasons.append(f"model '{model}': gpu_hour_usd is 0 or more and tokens_per_hour above 0")
        if not locations:
            return reasons + [f"model '{model}': no location"]
        offered = entry.get("locations")
        return reasons + [f"model '{model}' is not offered in '{l}'" for l in locations if offered is not None and l not in offered]

    def deployments(self, team, alias, model, locations):
        entry = self._model(model) or {}
        timeout = str(entry.get("timeout_seconds", 120))
        served = entry.get("served_name") or model
        params = {"model": f"hosted_vllm/{served}", "api_base": str(entry["endpoint"]).rstrip("/") + "/v1",
                  "timeout": timeout, "stream_timeout": timeout}
        if entry.get("key_env"):
            params["api_key"] = f"os.environ/{entry['key_env']}"
        info = {"base_model": f"hosted_vllm/{served}", "licence": entry.get("licence")}
        derived = derived_price(entry.get("price"))
        if derived:
            params.update(input_cost_per_token=derived[0], output_cost_per_token=derived[0])
            info.update(input_cost_per_token=derived[0], output_cost_per_token=derived[0], cost_basis=derived[1])
        else:
            inp, out = self.price(model, None) or (0.0, 0.0)
            params.update(input_cost_per_token=inp, output_cost_per_token=out)
            info.update(input_cost_per_token=inp, output_cost_per_token=out)
            if self.price(model, None) is None:
                info["cost_basis"] = "no price set"
        for k, n in (("context_length", "max_input_tokens"), ("output_tokens", "max_output_tokens")):
            if entry.get(k):
                info[n] = entry[k]
        return [Deployment(model_name=f"{team}-{alias}", order=i + 1, litellm_params=dict(params),
                           model_info={**info, "location": l}) for i, l in enumerate(locations)]

    def price(self, model, location):
        p = (self._model(model) or {}).get("price") or {}
        d = derived_price(p)
        if d:
            return d[0], d[0]
        if p.get("input") is None or p.get("output") is None:
            return None
        return float(p["input"]) / 1e6, float(p["output"]) / 1e6
