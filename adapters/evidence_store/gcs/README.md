# gcs (evidence store)

Cloud Storage, write-once: objects created with ifGenerationMatch=0, a retention policy, the runner may create and read only.

- Code: `onedoorai.adapters.evidence_store.gcs:CloudStorage`, registered as `gcs` in the `onedoorai.evidence_store` entry-point group.
- Conformance tests with pretend services: `tests/test_adapters.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`;
  Certified only for a release with its own live pass.
