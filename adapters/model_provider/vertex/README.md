# vertex (model provider)

Vertex AI (Gemini on Google Cloud): deployment rows, location rules, prices from the catalogue.

- Code: `onedoorai.adapters.model_provider.vertex:Vertex`, registered as `vertex` in the `onedoorai.model_provider` entry-point group.
- Conformance tests with pretend services: `tests/test_adapters.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`;
  Certified only for a release with its own live pass.
