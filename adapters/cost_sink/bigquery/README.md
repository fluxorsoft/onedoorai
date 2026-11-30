# bigquery (cost sink)

BigQuery through Cloud Logging: one usage line per call on stdout; a parameterised reader for the gate and the dashboard.

- Code: `onedoorai.adapters.cost_sink.bigquery:BigQuery`, registered as `bigquery` in the `onedoorai.cost_sink` entry-point group.
- Conformance tests with pretend services: `tests/test_adapters.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`;
  Certified only for a release with its own live pass.
