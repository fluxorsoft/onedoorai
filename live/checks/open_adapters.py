"""The open edition's adapters against the real services of a running Compose stack (the reference VM): the PostgreSQL
cost sink and the files evidence store. Prints one JSON line per check and, last, the results for scripts/levels.py
(live/results/<release>.json is written from that line by the person running the live test, never typed).

  COST_SINK_READER_DSN   the dashboard's role (SELECT only) on the database the gateway writes to (COST_SINK=postgres)
  COST_SINK_WRITER_DSN   the gateway's role (INSERT only)
  LIVE_TASK_PREFIX       a task id prefix the gateway itself wrote through a real call (the sink's records of that call)
  EVIDENCE_DIR           the files evidence store's folder, as the gate used it (--store files)
  LIVE_EVIDENCE_ALIAS    an alias the gate stored a run under in that folder (its evidence is read back)
  LIVE_RELEASE, LIVE_RUN, LIVE_REGION   what the results file says

  python live/checks/open_adapters.py [postgres files]   only the named checks (default: both)

Nothing here prints a connection string, a password or a word of a prompt.
"""
import datetime
import json
import os
import stat
import sys

from onedoorai.core import adapters as core


def say(**kw):
    print(json.dumps(kw), flush=True)


def _refused(dsn, sql):
    import psycopg

    try:
        with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as c:
            c.execute(sql)
        return "allowed"
    except psycopg.errors.InsufficientPrivilege as e:
        return f"refused: {type(e).__name__}"


def cost_sink():
    reader = core.load("cost_sink", "postgres", dsn_env="COST_SINK_READER_DSN")
    writer = core.load("cost_sink", "postgres", dsn_env="COST_SINK_WRITER_DSN")
    prefix = os.environ["LIVE_TASK_PREFIX"]
    rows = list(reader.query(task_prefix=prefix))
    mark = "live-adapter-test." + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    writer.write({"task": mark, "team": "live", "key": "live", "name": "live", "ok": True, "cost_usd": 0.0})
    back = list(reader.query(task_prefix=mark))
    sneaky = list(reader.query(task_prefix="x' OR '1'='1"))
    reader_insert = _refused(os.environ["COST_SINK_READER_DSN"], "INSERT INTO llm_usage (record) VALUES ('{}')")
    writer_select = _refused(os.environ["COST_SINK_WRITER_DSN"], "SELECT count(*) FROM llm_usage")
    writer_delete = _refused(os.environ["COST_SINK_WRITER_DSN"], "DELETE FROM llm_usage WHERE task = 'none'")
    say(adapter="postgres", gateway_rows=len(rows), tasks=sorted({r.get("task") for r in rows})[:5],
        cost_usd=round(sum(float(r.get("cost_usd") or 0) for r in rows), 6), every_row_has_at=all("_at" in r for r in rows),
        written_and_read=len(back), injection_rows=len(sneaky), reader_insert=reader_insert, writer_select=writer_select,
        writer_delete=writer_delete)
    return (len(rows) > 0 and all(str(r.get("task", "")).startswith(prefix) for r in rows) and len(back) == 1
            and not sneaky and reader_insert.startswith("refused") and writer_select.startswith("refused")
            and writer_delete.startswith("refused"))


def evidence_store():
    store = core.load("evidence_store", "files")
    alias = os.environ.get("LIVE_EVIDENCE_ALIAS")
    gate_runs = [r for r in store.list(alias)] if alias else []
    gate_json = None
    if gate_runs:
        gate_json = json.loads(store.get(store.uri(alias, gate_runs[-1].run_id, "evidence.json")))
    run = "live-" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    store.put("adapter-live-test", run, {"note.json": b'{"live": true}'})
    back = store.get(store.uri("adapter-live-test", run, "note.json"))
    try:
        store.put("adapter-live-test", run, {"note.json": b'{"live": false}'})
        again = "overwritten"
    except core.EvidenceExists as e:
        again = f"refused: {type(e).__name__}"
    mode = stat.S_IMODE(os.stat(store._path("adapter-live-test", run, "note.json")).st_mode)
    try:
        store.get("file:///etc/passwd")
        outside = "read"
    except ValueError:
        outside = "refused"
    say(adapter="files", gate_runs=len(gate_runs), gate_status=(gate_json or {}).get("status"),
        get=back.decode(), second_put=again, mode=oct(mode), outside_the_folder=outside,
        listed=len(list(store.list("adapter-live-test"))))
    return (back == b'{"live": true}' and again.startswith("refused") and mode == 0o444 and outside == "refused"
            and (not alias or (gate_runs and gate_json is not None)))


CHECKS = (("cost_sink", "postgres", cost_sink), ("evidence_store", "files", evidence_store))


def main(only=()):
    results = []
    for kind, name, fn in CHECKS:
        if only and name not in only:
            continue
        try:
            ok = fn()
        except Exception as e:  # the type and a short message only: never a connection string
            say(adapter=name, error=f"{type(e).__name__}: {str(e)[:200]}")
            ok = False
        results.append({"kind": kind, "name": name, "test": "live/checks/open_adapters.py", "result": "pass" if ok else "fail"})
    out = {"live": True, "release": os.environ.get("LIVE_RELEASE", "1.1.5"), "date": datetime.date.today().isoformat(),
           "region": os.environ.get("LIVE_REGION", ""), "run": os.environ.get("LIVE_RUN", ""), "adapters": results}
    print("LIVE_RESULTS " + json.dumps(out), flush=True)
    return 0 if all(r["result"] == "pass" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
