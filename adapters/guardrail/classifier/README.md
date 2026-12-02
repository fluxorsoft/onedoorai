# classifier (guardrail)

A prompt-injection classifier, a layer of the open guardrail: Qwen3Guard-Gen-0.6B (default, Apache-2.0, in the door's
classifier image) or Llama Prompt Guard 2 86M (Llama 4 Community Licence: you accept it and download the model; never in
our images). It reads the caller's turns only, never the system prompt; requests only; the normaliser's readings and
510-token windows; a self-test at start-up; any error refuses the call.

- Code: `onedoorai.adapters.guardrail.classifier:Classifier`, registered as `classifier` in the `onedoorai.guardrail`
  entry-point group. Needs `onedoorai[classifier]` (transformers below 5). On with `DOOR_CLASSIFIER`.
- Off by default on a machine without a GPU (seconds a check); every usage record says `prompt_injection: "off"` then.
- Conformance tests: `tests/test_guardrails.py` (pretend engines), on every change; with the real models:
  `tests/test_guardrail_models.py` (asked for, CPU).
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
