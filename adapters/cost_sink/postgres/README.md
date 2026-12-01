# postgres (cost sink)

PostgreSQL: one row per usage record (the whole record as `jsonb`, and the columns a reader filters on), an index on
`task` for the sample trace, and a parameterised reader for the gate and the dashboard. Needs `onedoorai[postgres]`
(psycopg 3; the gateway image already has it, from LiteLLM).

- Code: `onedoorai.adapters.cost_sink.postgres:Postgres`, registered as `postgres` in the `onedoorai.cost_sink`
  entry-point group. The table, its indexes and two roles (writer: INSERT only; reader: SELECT only):
  `src/onedoorai/adapters/cost_sink/postgres.sql`.
- The gateway writes to it only when `COST_SINK=postgres` is set (off by default), with the connection string in
  `COST_SINK_DSN` or a file named by `COST_SINK_DSN_FILE`; on a background thread, so the database never holds up or
  fails a call. The usage line on stdout is written as before. If 10,000 records are already waiting, a record is
  dropped from PostgreSQL only (stdout keeps it), counted, and logged as `llm cost sink dropped records` with
  `dropped_total` (at once, then at most once a minute): alert on that line.
- Conformance tests: `tests/test_adapters.py` with a pretend connection on every change, and against a real PostgreSQL
  16 in CI (`ONEDOORAI_TEST_PG`).
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
