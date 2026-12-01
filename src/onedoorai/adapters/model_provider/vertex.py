"""Vertex AI (Gemini on Google Cloud): the model provider of the Google Cloud edition.

The same rows gateways/litellm/config makes with Terraform (one per team model and location; order = failover order;
the team's own project, where the gateway may only predict), so the two can be compared. Prices come from the catalogue
(`price`, USD per million tokens), never guessed.
"""
from ...core.adapters import Deployment


class Vertex:
    name = "vertex"
    cloud = "gcp"  # the cloud it belongs to (shown by the dashboard; None: any cloud)

    def __init__(self, catalogue=None, projects=None):
        self.catalogue = catalogue or {}
        self.projects = projects or {}  # {team: the team's project}

    def _model(self, model):
        return (self.catalogue.get("models") or {}).get(model)

    def check(self, model, locations):
        entry = self._model(model)
        if entry is None:
            return [f"model '{model}' is not in the catalogue"]
        if (entry.get("provider") or "vertex") != self.name:
            return [f"model '{model}' has provider '{entry.get('provider')}', not {self.name}"]
        if not locations:
            return [f"model '{model}': no location"]
        offered = entry.get("locations")
        return [f"model '{model}' is not offered in '{l}'" for l in locations if offered is not None and l not in offered]

    def deployments(self, team, alias, model, locations):
        entry = self._model(model) or {}
        timeout = str(entry.get("timeout_seconds", 45))
        info = {"base_model": model}
        price = self.price(model, None)
        if price:
            info.update(input_cost_per_token=price[0], output_cost_per_token=price[1])
        for k, n in (("context_length", "max_input_tokens"), ("output_tokens", "max_output_tokens")):
            if entry.get(k):
                info[n] = entry[k]
        return [Deployment(model_name=f"{team}-{alias}", order=i + 1, model_info=dict(info),
                           litellm_params={"model": f"vertex_ai/{model}", "vertex_project": self.projects.get(team),
                                           "vertex_location": l, "timeout": timeout, "stream_timeout": timeout})
                for i, l in enumerate(locations)]

    def price(self, model, location):
        p = (self._model(model) or {}).get("price") or {}
        if p.get("input") is None or p.get("output") is None:
            return None
        return float(p["input"]) / 1e6, float(p["output"]) / 1e6
