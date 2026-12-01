"""PostgreSQL: a cost sink for the open edition (onedoorai[postgres], psycopg 3).

write(): one row per usage record, the whole record (CONTRACT section 6) in `record` (jsonb) and the columns a reader
filters on beside it. Never the words: the usage record holds none. The gateway writes through
onedoorai.core.adapters.write_cost on a background thread (onedoorai.litellm.usage, COST_SINK=postgres), so a slow or
absent database never holds up or fails a call; failures are counted and logged.

query(): the records back, for the gate and the dashboard, oldest first, at most `limit`. Filters are parameters, never
pasted into the SQL; a task prefix is matched with LIKE on an index (text_pattern_ops), its wildcards escaped. Each
record comes back with `_at`, the time the row was written (ISO 8601, UTC).

The table and its indexes: CREATE below (also `onedoorai/adapters/cost_sink/postgres.sql`, for psql). Give the gateway's
role INSERT only, and the dashboard's role SELECT only (the SQL file does both).

Settings (references, never a value): `dsn_file` (a file holding the connection string, such as a mounted secret) or
`dsn_env` (the name of an environment variable holding it; default COST_SINK_DSN); `table` (default llm_usage).
"""
import datetime
import json
import os
import re
import threading

TABLE = re.compile(r"^[a-z_][a-z0-9_]{0,62}(\.[a-z_][a-z0-9_]{0,62})?$")
COLUMNS = ("task", "team", "key", "name", "model", "ok", "cost_usd", "input_tokens", "output_tokens")

CREATE = """
CREATE TABLE IF NOT EXISTS {table} (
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
CREATE INDEX IF NOT EXISTS {index}_task ON {table} (task text_pattern_ops);
CREATE INDEX IF NOT EXISTS {index}_team_at ON {table} (team, at);
CREATE INDEX IF NOT EXISTS {index}_at ON {table} (at);
"""


def _connect(dsn, timeout):
    import psycopg

    return psycopg.connect(dsn, autocommit=True, connect_timeout=timeout)


def _like(prefix):
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _number(value, kind):
    try:
        return kind(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class Postgres:
    name = "postgres"
    cloud = None  # the cloud it belongs to (shown by the dashboard; None: any cloud)

    def __init__(self, dsn=None, dsn_file=None, dsn_env="COST_SINK_DSN", table="llm_usage", connect=None, limit=100000,
                 timeout=5):
        if not TABLE.match(table or ""):
            raise ValueError(f"table '{table}' is not a plain table name")
        self.table, self.limit, self.timeout = table, int(limit), int(timeout)
        self._dsn, self._dsn_file, self._dsn_env = dsn, dsn_file, dsn_env
        self._connect = connect or _connect
        self._conn = None
        self._lock = threading.Lock()

    def dsn(self):
        if self._dsn:
            return self._dsn
        if self._dsn_file:
            with open(self._dsn_file, encoding="utf-8") as f:
                return f.read().strip()
        value = os.environ.get(self._dsn_env or "")
        if not value:
            raise ValueError(f"the cost sink's connection string is needed (dsn_file, or {self._dsn_env})")
        return value

    def _cursor_run(self, sql, params=(), fetch=False):
        with self._lock:
            for attempt in (1, 2):  # a dropped connection is opened again once
                if self._conn is None:
                    self._conn = self._connect(self.dsn(), self.timeout)
                try:
                    cur = self._conn.cursor()
                    cur.execute(sql, params)
                    return cur.fetchall() if fetch else None
                except Exception:
                    try:
                        self._conn.close()
                    except Exception:
                        pass
                    self._conn = None
                    if attempt == 2:
                        raise

    def create(self):
        """Makes the table and its indexes (for an operator or a test; the dashboard never calls it)."""
        index = self.table.replace(".", "_")
        for statement in [s.strip() for s in CREATE.format(table=self.table, index=index).split(";") if s.strip()]:
            self._cursor_run(statement)

    def write(self, record):
        r = dict(record)
        values = (r.get("task"), r.get("team"), r.get("key"), r.get("name"), r.get("model"),
                  None if r.get("ok") is None else bool(r.get("ok")), _number(r.get("cost_usd"), float),
                  _number(r.get("input_tokens"), int), _number(r.get("output_tokens"), int), json.dumps(r))
        self._cursor_run(f"INSERT INTO {self.table} ({', '.join(COLUMNS)}, record) "
                         f"VALUES ({', '.join(['%s'] * len(COLUMNS))}, %s::jsonb)", values)

    def query(self, *, team=None, task_prefix=None, since=None):
        where, params = [], []
        if team is not None:
            where.append("team = %s")
            params.append(team)
        if task_prefix is not None:
            where.append("task LIKE %s ESCAPE '\\'")
            params.append(_like(task_prefix))
        if since is not None:
            where.append("at >= %s::timestamptz")
            params.append(since)
        sql = (f"SELECT record, at FROM {self.table}" + (" WHERE " + " AND ".join(where) if where else "")
               + f" ORDER BY at, id LIMIT {self.limit}")
        for record, at in self._cursor_run(sql, tuple(params), fetch=True) or []:
            row = json.loads(record) if isinstance(record, (str, bytes)) else dict(record)
            if isinstance(at, datetime.datetime):
                at = at.astimezone(datetime.timezone.utc).isoformat()
            row["_at"] = at
            yield row
