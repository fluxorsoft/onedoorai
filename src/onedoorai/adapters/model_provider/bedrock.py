"""Amazon Bedrock: the model provider of the AWS edition. LiteLLM calls a model as `bedrock/converse/<model>` in the
region given (`aws_region_name`), with the door's own task role (boto3 finds it): no key in a row, in settings or in a
file.

- `model` is a Bedrock model id or inference profile, as Bedrock names it: `amazon.nova-micro-v1:0`, or a cross-region
  profile such as `eu.amazon.nova-micro-v1:0` (Bedrock then routes the call to a region of that geography: the catalogue's
  residency label says which, e.g. `eu`).
- A location is an AWS region the door calls (`eu-north-1`); one row per location, in order: the failover order.
- Prices from the catalogue (`price`, USD per million tokens), as for Vertex: given to LiteLLM for its cost figures and to
  evaluators as model facts. Without a price, LiteLLM's own price list is used.

The rows are the ones gateways/litellm/config makes with Terraform for an AWS team (tests/test_providers.py checks the same).
"""
import re

from ...core.adapters import Deployment

REGION = re.compile(r"^[a-z]{2}(-gov)?-[a-z]+-\d$")


class Bedrock:
    name = "bedrock"
    cloud = "aws"  # the cloud it belongs to (shown by the dashboard)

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
        reasons = [f"model '{model}': '{l}' is not an AWS region" for l in locations if not REGION.match(str(l))]
        offered = entry.get("locations")
        reasons += [f"model '{model}' is not offered in '{l}'" for l in locations if offered is not None and l not in offered]
        return reasons

    def deployments(self, team, alias, model, locations):
        entry = self._model(model) or {}
        timeout = str(entry.get("timeout_seconds", 45))
        info = {"base_model": f"bedrock/{model}"}
        price = self.price(model, None)
        for k, n in (("context_length", "max_input_tokens"), ("output_tokens", "max_output_tokens")):
            if entry.get(k):
                info[n] = entry[k]
        rows = []
        for i, l in enumerate(locations):
            params = {"model": f"bedrock/converse/{model}", "aws_region_name": l, "timeout": timeout, "stream_timeout": timeout}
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
