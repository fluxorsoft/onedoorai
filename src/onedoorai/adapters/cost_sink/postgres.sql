-- The PostgreSQL cost sink's table (onedoorai.adapters.cost_sink.postgres), for psql:
--   psql "$ADMIN_DSN" -v writer_password="'...'" -v reader_password="'...'" -f postgres.sql
-- Run it once, as the database's owner, in the database the sink writes to. The gateway's role may INSERT only; the
-- dashboard's role may SELECT only. Change the role names to suit; the passwords come from your secret store.
CREATE TABLE IF NOT EXISTS llm_usage (
  id            bigserial PRIMARY KEY,
  at            timestamptz NOT NULL DEFAULT now(),
  task          text,
  team          text,
  key           text,
  name          text,
  model         text,
  ok            boolean,
  cost_usd      double precision,
  input_tokens  bigint,
  output_tokens bigint,
  record        jsonb NOT NULL
);
-- the sample trace joins on task (<eval_id>.<sample uuid>) by prefix: an index for LIKE 'prefix%'
CREATE INDEX IF NOT EXISTS llm_usage_task ON llm_usage (task text_pattern_ops);
CREATE INDEX IF NOT EXISTS llm_usage_team_at ON llm_usage (team, at);
CREATE INDEX IF NOT EXISTS llm_usage_at ON llm_usage (at);

-- The cost reports (docs/reports: the same six views as BigQuery on Google Cloud), over the same record. None holds a
-- question or an answer. Days and months are UTC.
CREATE OR REPLACE VIEW usage_by_team_day AS
SELECT (at AT TIME ZONE 'UTC')::date AS day, team, count(*) AS calls, count(*) FILTER (WHERE NOT ok) AS failures,
       sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens, round(sum(cost_usd)::numeric, 4) AS cost_usd
FROM llm_usage GROUP BY 1, 2;
CREATE OR REPLACE VIEW usage_by_team_month AS
SELECT date_trunc('month', at AT TIME ZONE 'UTC')::date AS month, team, count(*) AS calls,
       count(*) FILTER (WHERE NOT ok) AS failures, sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
       round(sum(cost_usd)::numeric, 2) AS cost_usd
FROM llm_usage GROUP BY 1, 2;
CREATE OR REPLACE VIEW usage_by_model_place AS
SELECT (at AT TIME ZONE 'UTC')::date AS day, team, model, record->>'project' AS project, record->>'location' AS location,
       count(*) AS calls, round(sum(cost_usd)::numeric, 4) AS cost_usd
FROM llm_usage WHERE ok GROUP BY 1, 2, 3, 4, 5;
CREATE OR REPLACE VIEW usage_by_task AS
SELECT (at AT TIME ZONE 'UTC')::date AS day, team, task, count(*) AS calls, round(sum(cost_usd)::numeric, 4) AS cost_usd
FROM llm_usage WHERE task IS NOT NULL GROUP BY 1, 2, 3;
CREATE OR REPLACE VIEW failures_by_kind AS
SELECT (at AT TIME ZONE 'UTC')::date AS day, team, name, record->>'error' AS error, record->>'error_code' AS error_code,
       count(*) AS calls
FROM llm_usage WHERE NOT ok GROUP BY 1, 2, 3, 4, 5;
CREATE OR REPLACE VIEW usage_by_person_month AS
SELECT date_trunc('month', at AT TIME ZONE 'UTC')::date AS month, team, key AS person_key, count(*) AS calls,
       round(sum(cost_usd)::numeric, 2) AS cost_usd
FROM llm_usage WHERE strpos(key, '.') > 0 GROUP BY 1, 2, 3;

CREATE ROLE usage_writer LOGIN PASSWORD :writer_password;
GRANT INSERT ON llm_usage TO usage_writer;
GRANT USAGE ON SEQUENCE llm_usage_id_seq TO usage_writer;

CREATE ROLE usage_reader LOGIN PASSWORD :reader_password;
GRANT SELECT ON llm_usage TO usage_reader;
GRANT SELECT ON usage_by_team_day, usage_by_team_month, usage_by_model_place, usage_by_task, failures_by_kind,
  usage_by_person_month TO usage_reader;
