# rules (guardrail)

The rule check ("rules+"), a layer of the open guardrail: pure Python in the door's process, about 0.05 ms a check.
Refuses card numbers (Luhn), a sort code with an account number, IBANs (mod-97), UK National Insurance numbers, links to
hosts not on `URL_ALLOW`, and, on requests, the common instruction-override phrases. A floor, not a detector.

- Code: `onedoorai.adapters.guardrail.rules:Rules`, registered as `rules` in the `onedoorai.guardrail` entry-point group.
  Run by the door's bridge (`DOOR_GUARDRAILS`, [GUARDRAILS](../../../docs/GUARDRAILS.md)).
- Conformance tests: `tests/test_guardrails.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
