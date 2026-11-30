# model-armor (guardrail)

Model Armor: every message and every answer checked, or no call; the refusal names the filters.

- Code: `onedoorai.adapters.guardrail.model_armor:ModelArmor`, registered as `model-armor` in the `onedoorai.guardrail` entry-point group.
- Conformance tests with pretend services: `tests/test_adapters.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`;
  Certified only for a release with its own live pass.
