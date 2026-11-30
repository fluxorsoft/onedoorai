# google (identity)

Google sign-in: Google ID tokens (agents, the runner) and IAP assertions (pages behind Identity-Aware Proxy).

- Code: `onedoorai.adapters.identity.google:GoogleIdentity`, registered as `google` in the `onedoorai.identity` entry-point group.
- Conformance tests with pretend services: `tests/test_adapters.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`;
  Certified only for a release with its own live pass.
