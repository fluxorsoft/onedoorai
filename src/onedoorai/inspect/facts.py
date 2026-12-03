"""Model facts for Inspect runs through a door that does not serve them (MODEL_INFO_ON off, the default).

Inspect's litellm-proxy provider then runs with model_info=false and knows no context window or price, so its .eval
logs carry no cost. register() tells Inspect the facts from the catalogue instead, through its public set_model_info,
under the name Inspect looks up first for such a model: "litellm-proxy/<the door's model name>".

Prices in the catalogue are USD per million tokens (schema 3, optional, per catalogue model):

  models:
    gemini-3.5-flash:
      price: {input: 0.30, output: 2.50}      # USD per million tokens
      context_length: 1048576                  # optional
      output_tokens: 65536                     # optional

A vllm model's derived price ({gpu_hour_usd, tokens_per_hour, ...}, 1.1.6) is registered as one blended price for input
and output, gpu_hour_usd / tokens_per_hour per token, the same as the door charges.

A model with no price in the catalogue is left to Inspect (no cost in the log), never guessed.
"""

PROVIDER = "litellm-proxy"


def catalogue_facts(catalogue, model):
    """The facts the catalogue gives for one of its models, or None: {input, output, context_length, output_tokens}."""
    entry = ((catalogue or {}).get("models") or {}).get(model) or {}
    price = entry.get("price") or {}
    if price.get("gpu_hour_usd") is not None and price.get("tokens_per_hour"):
        # 1.1.6 (D8), a vllm model's derived price: one blended price for input and output, as the door charges it
        # (gpu_hour_usd / tokens_per_hour per token): an estimate, which the evidence's cost_note says
        blended = float(price["gpu_hour_usd"]) / float(price["tokens_per_hour"]) * 1_000_000
        return {"input": blended, "output": blended,
                "context_length": entry.get("context_length"), "output_tokens": entry.get("output_tokens")}
    if price.get("input") is None or price.get("output") is None:
        return None
    return {"input": float(price["input"]), "output": float(price["output"]),
            "context_length": entry.get("context_length"), "output_tokens": entry.get("output_tokens")}


def door_names(catalogue, team, team_file):
    """{door model name: catalogue model} for one team: the names its keys call ("<team>-<alias>")."""
    return {f"{team}-{alias}": m.get("model") for alias, m in ((team_file or {}).get("models") or {}).items()}


def register(catalogue, team, team_file, provider=PROVIDER):
    """Registers the catalogue's facts with Inspect for every model of the team that has a price. Returns
    {Inspect model name: facts} for what was registered."""
    from inspect_ai.model import ModelCost, ModelInfo, set_model_info

    done = {}
    for name, model in sorted(door_names(catalogue, team, team_file).items()):
        facts = catalogue_facts(catalogue, model)
        if facts is None:
            continue
        info = ModelInfo(context_length=facts["context_length"], output_tokens=facts["output_tokens"],
                         cost=ModelCost(input=facts["input"], output=facts["output"], input_cache_write=0.0,
                                        input_cache_read=0.0))
        set_model_info(f"{provider}/{name}", info)
        done[f"{provider}/{name}"] = facts
    return done
