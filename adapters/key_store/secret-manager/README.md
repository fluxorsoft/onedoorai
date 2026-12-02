# secret-manager (key store)

Google Cloud Secret Manager: where the key step writes each team, person, agent and eval key's value, in the team's own
project (`llm-gateway-key`, `llm-key-<handle>`, `llm-eval-key-<role>`), and where the eval gate reads the eval keys. The
default key store, and the code the key step used before key stores were adapters, unchanged.

- Code: `onedoorai.adapters.key_store.secret_manager:SecretManager`, registered as `secret-manager` in the
  `onedoorai.key_store` entry-point group. Settings: none; it uses the runner's own identity (the metadata server).
- A value is added as a new version; a deleted key's versions are disabled, so its value can no longer be read.
- Conformance tests: `tests/test_key_store.py` (a pretend Secret Manager), on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
