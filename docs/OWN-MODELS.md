# Your own models on vLLM

From 1.1.6, a model you serve yourself on [vLLM](https://docs.vllm.ai) can sit behind the door beside the cloud models.
Every call to it is checked by the same guardrail, counted against the same budgets and recorded in the same usage
records as any other call.

## Who owns what

| OneDoorAI | You |
|---|---|
| the endpoint's settings in the catalogue | the machines and GPUs |
| the authentication to the endpoint (the key, by reference) | vLLM, its version and its flags |
| routing, retries and fallbacks | the model weights, and accepting their licence |
| the guardrail on every question and answer | capacity and performance |
| usage records, budgets and cost | keeping vLLM running |

OneDoorAI never hosts vLLM, and no GPU hardware is certified. The door calls vLLM's OpenAI-compatible server only.

## The catalogue

```yaml
models:
  qwen3-own:
    provider: vllm
    endpoint: "https://vllm.models.corp.example.com"   # vLLM's address: https://host[:port]
    served_name: Qwen/Qwen3-0.6B                         # vLLM's --served-model-name; the catalogue name when left out
    licence: Apache-2.0                                  # required: an SPDX id, or other:<name>
    key_env: VLLM_API_KEY_QWEN                           # optional: VLLM_API_KEY or VLLM_API_KEY_<NAME>
    locations: [on-prem-eu]                              # a free label, recorded in each usage record
    review_by: "2027-06-01"
    timeout_seconds: 120                                 # the default
    price: {input: 0.10, output: 0.20}                   # USD per million tokens, or a derived price (below)
```

A team then names the model as any other (`models: {own: {model: qwen3-own, locations: [on-prem-eu]}}`). A
`fallbacks` entry to a cloud or Ollama model is worth having: when vLLM stops answering, the router's retries and
cooldown move calls to the fallback. The door makes no health call on the request path.

`licence` is in every row's `model_info` and in the eval gate's evidence for the model.

## Cost

Every usage record (schema 3, [CONTRACT.md](CONTRACT.md) section 6) says where its cost came from, in `cost_source`:

- `configured`: `price: {input, output}` per million tokens, your own price.
- `derived`: `price: {gpu_hour_usd, tokens_per_hour, estimated_on, basis}`. One blended price per token,
  `gpu_hour_usd / tokens_per_hour`, for input and output alike. It is an estimate, never a bill: the record carries
  `cost_basis` with the inputs, and `estimated_on` and `basis` (how you measured tokens per hour) are required.
- No price: cost 0 and `cost_basis: "no price set"`, so budgets do not count the model. Set a price to count it.

Measure `tokens_per_hour` from a load test of your own traffic on your own hardware, and set it again after any change
to the hardware, vLLM's flags or the model.

## The key

Start vLLM with an API key (vLLM's `VLLM_API_KEY` variable or `--api-key`) and name it with `key_env`. The value is never
in the settings, the rows or Terraform state: the row says `os.environ/<key_env>`.

- Open edition: store it in the key store as `platform/vllm-api-key` (as the Gemini key, [KEY-STORE.md](KEY-STORE.md))
  and give the door `<key_env>_SECRET: platform/vllm-api-key`; the door reads it at start, and stops if a row names a
  key that is not stored.
- Google Cloud: put it in a Secret Manager secret in the platform project and name it in `own_model_endpoints`
  (`key_secret`, below). The gateways read it; the admin service does not.

## Open edition

Any endpoint you control. The example Compose file runs vLLM beside the door, on the door's network, with no port on
the host:

```sh
cd open
sudo install -d -m 0700 -o 65532 -g 65532 keys/platform/vllm-api-key
openssl rand -hex 24 | sudo install -m 0600 -o 65532 -g 65532 /dev/stdin keys/platform/vllm-api-key/1
docker compose -f compose.yaml -f examples/vllm/compose.vllm.yaml --profile vllm-cpu up -d vllm-cpu
```

`examples/vllm/compose.vllm.yaml` pins vLLM 0.34.0 by digest: profile `vllm-cpu` (any x86 or Arm machine; slow, for
small models and tests) and `vllm-gpu` (an NVIDIA GPU with the container toolkit). The catalogue's endpoint is then
`http://vllm:8000`. `VLLM_MODEL` and `VLLM_ARGS` in `.env` choose the model and vLLM's flags; the default,
Qwen/Qwen3-0.6B with `--reasoning-parser qwen3`, returns its thinking as `reasoning_content`, apart from the answer.

## Google Cloud

(Page 12 of [the diagrams](images/12-oidc-google.png) shows where a private vLLM endpoint sits in the platform.)

vLLM rows are allowed only at private endpoints that the platform lists:

```hcl
own_model_endpoints = [
  { name = "qwen", url = "https://vllm.models.corp.example.com", key_env = "VLLM_API_KEY_QWEN", key_secret = "vllm-qwen-key" },
  { name = "lab",  url = "http://10.60.0.9:8000", insecure_private = true },
]
private_dns_suffixes = ["models.corp.example.com"]   # names served only by a private Cloud DNS zone on the network
```

The config step refuses, at plan, a vllm row whose endpoint:

- is not in `own_model_endpoints` (with the list empty, the default, every vllm row is refused, as in 1.1.5);
- is not at a private address: an IPv4 address in RFC 1918 or the platform network's subnets, or a name under
  `.internal` or one of `private_dns_suffixes`. Public addresses and public names are refused;
- uses `http://` without `insecure_private = true`;
- names a `key_env` other than the listed endpoint's.

The gateways reach the endpoint through the platform's network (VPC egress), so vLLM runs on a VM, GKE or another
service in that network or one peered to it. Model Armor checks the questions and answers of vllm rows exactly as it
does vertex rows, streams included. The location label is recorded in each usage record.

## Checking an endpoint

```sh
onedoorai doctor --settings settings/current
```

asks each vllm model's `GET <endpoint>/v1/models` (with its key, where `key_env` is set in the shell) and says whether
the served name is listed. One JSON line per model; exit 1 when any fails. Nothing is changed.

`live/checks/vllm.py` is the live check against a real vLLM through the door: an answer, a stream, a test card number
refused, the reasoning returned apart, the usage record's `cost_source`, and the fallback with vLLM stopped.
