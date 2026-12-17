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

    def aggregate(self, kind, *, team=None, since=None, prefixes=None):
        """Optional (1.1.4): the usage records added up in the query (see the bigquery adapter's): kind "refusals"
        [{team, filter, calls}] or "by_task_prefix" [{prefix, calls, cost_usd, unknown, clouds}], only for `prefixes`
        when given; since 1.1.5 "prompt_injection" [{team, value, calls}] (value: "off" or the classifier's model, from the
        open edition's records). Filters are parameters, never pasted into the SQL."""
        where, params = [], []
        if team is not None:
            where.append("team = %s")
            params.append(team)
        if since is not None:
            where.append("at >= %s::timestamptz")
            params.append(since)
        if kind == "refusals":
            has = "(jsonb_typeof(record->'filters') = 'array' AND jsonb_array_length(record->'filters') > 0)"
            sql = (f"SELECT COALESCE(team, 'unknown'), f, count(*) FROM {self.table}, "
                   f"LATERAL jsonb_array_elements_text(CASE WHEN {has} THEN record->'filters' "
                   f"ELSE '[\"guardrail_unavailable\"]'::jsonb END) AS f "
                   f"WHERE ok = false AND ({has} OR record->>'error_code' = '503')"
                   + "".join(" AND " + w for w in where) + " GROUP BY 1, 2")
            return [{"team": a, "filter": b, "calls": int(c)} for a, b, c in self._cursor_run(sql, tuple(params), fetch=True) or []]
        if kind == "by_task_prefix":
            if prefixes:
                where.append("split_part(task, '.', 1) = ANY(%s)")
                params.append(list(prefixes))
            unknown = "(cost_usd IS NULL OR record->>'usage_known' = 'false')"
            sql = (f"SELECT split_part(task, '.', 1), count(*), sum(CASE WHEN {unknown} THEN 0 ELSE cost_usd END), "
                   f"count(*) FILTER (WHERE {unknown}), "
                   f"array_remove(array_agg(DISTINCT record->>'cloud'), NULL) FROM {self.table} "
                   f"WHERE COALESCE(task, '') <> ''" + "".join(" AND " + w for w in where) + " GROUP BY 1")
            return [{"prefix": p, "calls": int(n), "cost_usd": float(c or 0), "unknown": int(u), "clouds": sorted(cl or [])}
                    for p, n, c, u, cl in self._cursor_run(sql, tuple(params), fetch=True) or [] if p]
        if kind == "prompt_injection":  # since 1.1.5: the open edition's door says whether it checked prompt injection
            sql = (f"SELECT COALESCE(team, 'unknown'), record->>'prompt_injection', count(*) FROM {self.table} "
                   f"WHERE record ? 'prompt_injection'" + "".join(" AND " + w for w in where) + " GROUP BY 1, 2")
            return [{"team": a, "value": b, "calls": int(c)} for a, b, c in self._cursor_run(sql, tuple(params), fetch=True) or []]
        raise ValueError(f"no aggregate '{kind}'")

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


# ---- the AWS edition: the usage database made from inside the VPC (the runner's MODE=dbinit) --------------------------
def _with_database(dsn, database):
    import urllib.parse

    u = urllib.parse.urlsplit(dsn)
    return urllib.parse.urlunsplit(u._replace(path="/" + database))


def _password(dsn):
    import urllib.parse

    return urllib.parse.unquote(urllib.parse.urlsplit(dsn).password or "")


def init_database(admin_dsn, writer_dsn, reader_dsn, database="usage", connect=None):
    """Makes the usage records' database as open/postgres/init.sh does on the VM, but from the runner (RDS has no
    first-start script): the database, the table and its indexes (postgres.sql), and the two roles, the writer allowed
    INSERT only and the reader SELECT only. Safe to run again: what exists is kept, and each role's password is set to
    the one in its DSN (the platform's secrets). Passwords are passed as query parameters, never put in SQL text."""
    import pathlib

    connect = connect or (lambda dsn: __import__("psycopg").connect(dsn, autocommit=True, connect_timeout=15))
    with connect(admin_dsn) as c:
        if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database,)).fetchone():
            c.execute(f'CREATE DATABASE "{database}"')
    sql = pathlib.Path(__file__).with_name("postgres.sql").read_text(encoding="utf-8")
    statements = [s.strip() for s in "\n".join(l for l in sql.splitlines() if not l.lstrip().startswith("--")).split(";")]
    made = []
    with connect(_with_database(admin_dsn, database)) as c:
        for s in statements:
            if not s or s.upper().startswith("CREATE ROLE"):
                continue
            if s.upper().startswith("GRANT"):
                continue  # after the roles, below
            c.execute(s)
        for role, dsn in (("usage_writer", writer_dsn), ("usage_reader", reader_dsn)):
            exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
            # a password cannot be a bind parameter in CREATE/ALTER ROLE: quote_literal quotes it on the server side
            literal = c.execute("SELECT quote_literal(%s)", (_password(dsn),)).fetchone()[0]
            c.execute(f"{'ALTER' if exists else 'CREATE'} ROLE {role} LOGIN PASSWORD {literal}")
            made.append({"role": role, "action": "password set" if exists else "created"})
        for s in statements:
            if s.upper().startswith("GRANT"):
                c.execute(s)
    return {"message": "usage database", "database": database, "roles": made}


def main(argv=None):
    """python -m onedoorai.adapters.cost_sink.postgres init: the usage database from DATABASE_URL (the owner),
    USAGE_WRITER_DSN and USAGE_READER_DSN (the runner's secrets on AWS)."""
    import json
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if argv != ["init"]:
        print("usage: python -m onedoorai.adapters.cost_sink.postgres init", file=sys.stderr)
        return 2
    need = [n for n in ("DATABASE_URL", "USAGE_WRITER_DSN", "USAGE_READER_DSN") if not os.environ.get(n)]
    if need:
        print(json.dumps({"message": "usage database", "error": f"missing {', '.join(need)}"}), file=sys.stderr)
        return 2
    print(json.dumps(init_database(os.environ["DATABASE_URL"], os.environ["USAGE_WRITER_DSN"], os.environ["USAGE_READER_DSN"])), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
