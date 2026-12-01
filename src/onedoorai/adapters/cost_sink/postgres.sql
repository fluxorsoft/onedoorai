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

CREATE ROLE usage_writer LOGIN PASSWORD :writer_password;
GRANT INSERT ON llm_usage TO usage_writer;
GRANT USAGE ON SEQUENCE llm_usage_id_seq TO usage_writer;

CREATE ROLE usage_reader LOGIN PASSWORD :reader_password;
GRANT SELECT ON llm_usage TO usage_reader;
