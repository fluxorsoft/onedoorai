"""Azure OpenAI: the model provider of the Azure edition. LiteLLM calls a model as `azure/<deployment>` at the Azure
OpenAI resource of the row's location, with the door's own managed identity (LiteLLM's enable_azure_ad_token_refresh,
AZURE_CLIENT_ID): no key in a row, in settings or in a file.

- `model` is the catalogue's name for it (gpt-4o-mini); `deployment` is the deployment's name in the Azure OpenAI
  resource, the model's name when not given. `api_version` is the Azure OpenAI API version (default 2024-10-21, GA).
- A location is an Azure region (swedencentral); one row per location, in order: the failover order. The platform says
  which resource serves each region (`endpoints`, AZURE_OPENAI_ENDPOINTS as JSON {"swedencentral": "https://...")):
  a location with no endpoint is refused.
- Prices from the catalogue (`price`, USD per million tokens), as for Vertex: given to LiteLLM for its cost figures and to
  evaluators as model facts. Without a price, LiteLLM's own price list is used (by `azure/<model>`).

The rows are the ones gateways/litellm/config makes with Terraform for an Azure team (tests/test_azure_adapters.py).
"""
import json
import os
import re

from ...core.adapters import Deployment

REGION = re.compile(r"^[a-z]+[0-9]?$")
API_VERSION = "2024-10-21"
ENDPOINT = re.compile(r"^https://[a-z0-9][a-z0-9.-]*[a-z0-9](:[0-9]+)?$")


class AzureOpenAI:
    name = "azure-openai"
    cloud = "azure"  # the cloud it belongs to (shown by the dashboard)

    def __init__(self, catalogue=None, endpoints=None, environ=None):
        env = os.environ if environ is None else environ
        self.catalogue = catalogue or {}
        if endpoints is None:
            endpoints = json.loads(env.get("AZURE_OPENAI_ENDPOINTS") or "{}")
        self.endpoints = {k: str(v).rstrip("/") for k, v in (endpoints or {}).items()}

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
        reasons = [f"model '{model}': '{l}' is not an Azure region" for l in locations if not REGION.match(str(l))]
        offered = entry.get("locations")
        reasons += [f"model '{model}' is not offered in '{l}'" for l in locations if offered is not None and l not in offered]
        reasons += [f"model '{model}': the platform has no Azure OpenAI endpoint in '{l}'" for l in locations
                    if REGION.match(str(l)) and l not in self.endpoints]
        reasons += [f"the Azure OpenAI endpoint for '{l}' is not https://host: {self.endpoints[l]}" for l in locations
                    if l in self.endpoints and not ENDPOINT.match(self.endpoints[l])]
        return reasons

    def deployments(self, team, alias, model, locations):
        entry = self._model(model) or {}
        timeout = str(entry.get("timeout_seconds", 45))
        deployment = entry.get("deployment") or model
        info = {"base_model": f"azure/{model}"}
        price = self.price(model, None)
        for k, n in (("context_length", "max_input_tokens"), ("output_tokens", "max_output_tokens")):
            if entry.get(k):
                info[n] = entry[k]
        rows = []
        for i, l in enumerate(locations):
            params = {"model": f"azure/{deployment}", "api_base": self.endpoints.get(l, ""),
                      "api_version": entry.get("api_version") or API_VERSION, "timeout": timeout, "stream_timeout": timeout}
            row_info = dict(info, location=l)
            if price:
                params.update(input_cost_per_token=price[0], output_cost_per_token=price[1])
                row_info.update(input_cost_per_token=price[0], output_cost_per_token=price[1])
            rows.append(Deployment(model_name=f"{team}-{alias}", order=i + 1, litellm_params=params, model_info=row_info))
        return rows

    def price(self, model, location):
        p = (self._model(model) or {}).get("price") or {}
        if p.get("input") is None or p.get("output") is None:
            return None
        return float(p["input"]) / 1e6, float(p["output"]) / 1e6
