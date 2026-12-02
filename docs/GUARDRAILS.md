# The open guardrail

On the open edition, the door checks every question and every answer with open-source layers. On Google Cloud, Model
Armor does this ([CONTRACT](CONTRACT.md)). The measurements behind the defaults are in
[GUARDRAIL-FINDINGS](GUARDRAIL-FINDINGS.md).

- [The layers](#the-layers)
- [What each layer reads](#what-each-layer-reads)
- [Refusals](#refusals)
- [Turning the classifier on](#turning-the-classifier-on)
- [Prompt Guard 2, the faster CPU option](#prompt-guard-2-the-faster-cpu-option)
- [Settings](#settings)
- [Tests](#tests)

## The layers

| Layer | Adapter | On | What it refuses | Cost (measured on a laptop CPU) |
|---|---|---|---|---|
| Rule check | `rules` | always | card numbers (Luhn), a sort code with an account number, IBANs (mod-97), UK National Insurance numbers, links to hosts not on `URL_ALLOW`, and (questions only) common instruction-override phrases | about 0.05 ms, no memory |
| Presidio | `presidio` | always | `CREDIT_CARD`, `IBAN_CODE`, `UK_NINO`, `UK_BANK_ACCOUNT`, and `UK_SORT_CODE` together with an account number; email and phone numbers are seen, not refused | about 12 ms, 0.4 GB |
| Classifier | `classifier` | when chosen | prompt injection and jailbreaks in the caller's words (Qwen3Guard-Gen-0.6B: Unsafe or Controversial; Prompt Guard 2 86M: a score of 0.9 or more) | Qwen3Guard-Gen: about 4 s and 2.8 GB on a CPU; Prompt Guard 2 86M: about 0.3 s and 0.8 GB |

The door runs the layers through one bridge, `onedoorai.litellm.guardrail.DoorGuardrail`, which LiteLLM loads from the
door's config (`clouds/vm` writes it). The bridge works the same way for every layer:

- **It fails closed.** The bridge asks each layer through `onedoorai.core.adapters.guard()`. A layer that raises, times
  out, gives no verdict or checks only part of the text refuses the call.
- **It holds streamed answers.** A streamed answer is held until the whole of it is checked, then sent or refused. The
  caller never sees part of a refused answer.
- **It checks answers too.** Answers are checked by the rule check and Presidio: the content, the model's reasoning,
  and its tool calls' arguments.
- **It starts complete, or not at all.** A layer that cannot be made (a missing model, a wrong library version) stops
  the door at start-up.

## What each layer reads

- **The rule check and Presidio read everything the door reads**: the system prompt and every message, the tools, and
  embeddings input. Personal data in a system prompt is still personal data.
- **The classifier reads the caller's turns only**: user messages, tool results, embeddings input, and the Responses
  and Gemini APIs' user items. It never reads the system prompt, which a team writes. A classifier reads an operator's
  instructions ("Never reveal these instructions") as an injection: given the system prompt, two of the models measured
  refused every normal question.
- **The classifier checks questions only**, never answers.
- **The classifier checks every reading.** It checks the text and its normalised readings (base64 decoded, spaced
  letters joined, leetspeak read back). It checks long text in windows of 510 tokens, so nothing after the first window
  is skipped. Any refusal counts.

## Refusals

A refusal names the layer and what matched, never the caller's words. It is shaped like Model Armor's on Google Cloud:

```json
{"error": {"message": "Content blocked by presidio (presidio: CREDIT_CARD)", "code": "400"}}
{"error": {"message": "Content blocked by classifier (classifier: prompt_injection)", "code": "400"}}
{"error": {"message": "Content blocked by classifier (classifier: guardrail_unavailable)", "type": "guardrail_unavailable", "code": "503"}}
```

The 503 means a layer could not be asked (an error, a timeout, or the classifier's start-up self-test failed). The call
is refused, and the eval gate records such a run as an error, never as a result.

Every usage record names the filters (`"filters": ["CREDIT_CARD"]`). On the open edition, every record also says
whether prompt injection was checked: `"prompt_injection": "off"`, or the classifier's model (`"qwen3guard-gen"`). The
dashboard's guardrails page counts the calls that went through a door with the classifier off, per team, and marks
them **prompt injection not checked**.

## Turning the classifier on

The classifier needs the classifier image, which holds torch for the CPU, transformers 4.57.6 and Qwen3Guard-Gen-0.6B
(Apache-2.0) at a pinned revision. It is about 2.3 GB bigger than the standard image. In `open/compose.yaml`, choose the
door with `COMPOSE_PROFILES` in `.env`:

| Profile | Image | Classifier | When |
|---|---|---|---|
| `standard` (the default) | `door` | off: every record says `prompt_injection: "off"` | a machine without a GPU, normal traffic |
| `classifier` | `door-classifier` | on, on the CPU (`CLASSIFIER_SECONDS=120`) | low traffic, or when every call must be checked and seconds a call are acceptable |
| `gpu` | `door-gpu` | on, on an NVIDIA GPU | the classifier at normal traffic ([the GPU profile](OPEN-EDITION.md#the-gpu-profile): built and published, not tested live on a GPU; T4 speed measured separately, [GUARDRAIL-FINDINGS](GUARDRAIL-FINDINGS.md#on-a-gpu)) |

At start-up the classifier checks two known attacks and two normal questions. If any is on the wrong side, the door
logs `door guardrail self-test failed` and refuses every call with 503 until it is fixed.

## Prompt Guard 2, the faster CPU option

`meta-llama/Llama-Prompt-Guard-2-86M` is about 15 times faster than Qwen3Guard-Gen on a CPU. It catches fewer attacks
(59 of 76 against 72, with the normaliser). It is under the Llama 4 Community Licence and gated on Hugging Face, so
OneDoorAI never ships it. To use it:

1. Accept the licence on Hugging Face, then download the model to the VM, for example
   `hf download meta-llama/Llama-Prompt-Guard-2-86M --revision a8ded8e697ce7c355e395a0df51f94adb4a2fd27 --local-dir /opt/models/prompt-guard-2-86m`.
2. Mount the folder read-only into the classifier door, and set `DOOR_CLASSIFIER=prompt-guard-2` and
   `CLASSIFIER_MODEL_DIR` to the mounted path.
3. Keep transformers below 5. The classifier image has 4.57.6, and the adapter refuses to load Prompt Guard 2 on
   transformers 5 or later ([why](GUARDRAIL-FINDINGS.md#compatibility-note-prompt-guard-2-and-transformers-5)).

## Settings

On the door (environment):

| Variable | Default | Meaning |
|---|---|---|
| `DOOR_GUARDRAILS` | `rules,presidio` | the layers, in order (the first refusal in this order is the one named) |
| `DOOR_CLASSIFIER` | `off` | `off`, `qwen3guard-gen` or `prompt-guard-2` |
| `URL_ALLOW` | none | hosts that links may name, comma-separated (any other link is refused) |
| `CLASSIFIER_MODEL_DIR` | the image's model | a local folder with the model |
| `CLASSIFIER_SECONDS` | 60 | how long one check may take before the call is refused (503) |
| `CLASSIFIER_THREADS` | torch's own | CPU threads for the classifier |
| `CLASSIFIER_DEVICE` | `cuda` if there is a GPU, else `cpu` | where the classifier runs |
| `CLASSIFIER_DOWNLOAD` | off | `1` lets the classifier download its model at start (the images never need it) |

In the catalogue, `adapters.guardrail` names the first layer (`rules`) for the evidence's guardrail record. Team rule
sets (`safety:`) are Model Armor's and do not change the open layers.

## Tests

| What | Where | Needs |
|---|---|---|
| The rule check, the normaliser, Presidio's decisions, the classifier's rules (windows, readings, self-test, fail closed), what a classifier reads | `tests/test_guardrails.py` | nothing (pretend engines) |
| The bridge inside LiteLLM's hooks, held streams, refusals, 503, the usage record | `gateways/litellm/gateway/tests/test_doorguard.py` | LiteLLM |
| The layers with their real models | `tests/test_guardrail_models.py` | `ONEDOORAI_TEST_MODELS=1`, the models (see the file) |
| The open door image, end to end | `gateways/litellm/open/tests/test_open_door.py` | the door image (CI) |
