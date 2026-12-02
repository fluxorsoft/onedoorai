# presidio (guardrail)

Presidio's analyzer with spaCy `en_core_web_sm`, a layer of the open guardrail in the door's process: card numbers,
IBANs, UK National Insurance numbers and UK bank details (a sort code only with an account number) refuse; email and
phone numbers are seen, not refused. Threshold 0.5. The model is baked into the door image; nothing is downloaded at
start-up, and the public suffix list is the one bundled with tldextract.

- Code: `onedoorai.adapters.guardrail.presidio:Presidio`, registered as `presidio` in the `onedoorai.guardrail`
  entry-point group. Needs `onedoorai[presidio]` and `en_core_web_sm` (both in the open door images).
- Conformance tests: `tests/test_guardrails.py` (a pretend analyzer), on every change; with the real model:
  `tests/test_guardrail_models.py` (asked for, CPU).
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
