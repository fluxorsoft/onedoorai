"""onedoorai dashboard: serve the read-only dashboard (onedoorai[dashboard]); `onedoorai dashboard history` writes the
settings' Git history as a file (for an image with no clone).

Every setting is a flag or an environment variable (the flag wins):

  --settings   DASHBOARD_SETTINGS     the settings folder (catalogue.yaml, teams/, evidence/); default ./settings
  --history    DASHBOARD_HISTORY      a history file; without one, Git is read around the settings folder, if it can be
  --adapters   DASHBOARD_ADAPTERS     the adapters/ folder with each adapter's level.yaml
  --store      EVIDENCE_STORE         the evidence store adapter: gcs or s3 (EVIDENCE_BUCKET), or files (EVIDENCE_DIR); none: off
  --sink       COST_SINK              the cost sink adapter: bigquery (USAGE_DATASET) or postgres (COST_SINK_DSN or
                                      COST_SINK_DSN_FILE); none: off
  --max-bytes  DASHBOARD_MAX_BYTES    BigQuery: the most one query may bill (default 10 GiB; BigQuery refuses a bigger one)
  --days       DASHBOARD_DAYS         how far back usage records are read (default 90)
  --host       DASHBOARD_HOST         default 127.0.0.1;  --port DASHBOARD_PORT, default 8080
  --auth       DASHBOARD_AUTH         iap | identity | proxy | none (default none: loopback only), see auth.py
  --no-view    DASHBOARD_VIEW=off     no Inspect View bundles (links to the .eval files only)
  DASHBOARD_GBP_PER_USD               show pounds beside dollars at this rate (unset: dollars only)
  DASHBOARD_HELP_CONTACT              who to ask, in the help's last section (plain text; default: the platform team)
  DASHBOARD_WARM                      on (default): read every run's evidence when the dashboard starts; off: on the
                                      first page that needs it
  DASHBOARD_READERS                   how many evidence documents are read at once (default 64)
"""
import argparse
import os
import sys

DEFAULT_MAX_BYTES = 10 * 1024 ** 3


def _env(name, default=None):
    v = os.environ.get(name)
    return v if v not in (None, "") else default


def build(a):
    """(data, auth) from parsed arguments; raises ValueError with what is wrong."""
    from ..core.adapters import load
    from . import auth as auth_mod
    from .data import Data

    store = sink = None
    if a.store and a.store != "none":
        where = _env("EVIDENCE_BUCKET") if a.store in ("gcs", "s3") else _env("EVIDENCE_DIR") if a.store == "files" else None
        store = load("evidence_store", a.store, **({"bucket": where} if where else {}))
    if a.sink and a.sink != "none":
        settings = {}
        if a.sink == "bigquery":
            settings = {"max_bytes": int(a.max_bytes)}
        elif a.sink == "postgres" and _env("COST_SINK_DSN_FILE"):
            settings = {"dsn_file": _env("COST_SINK_DSN_FILE")}
        sink = load("cost_sink", a.sink, **settings)
    auth = auth_mod.make(a.auth, host=a.host, audience=_env("DASHBOARD_IAP_AUDIENCE") if a.auth == "iap" else _env("DASHBOARD_AUDIENCE"),
                         identity_name=_env("DASHBOARD_IDENTITY"), token_header=_env("DASHBOARD_TOKEN_HEADER"),
                         proxy_from=_env("DASHBOARD_PROXY_FROM"), user_header=_env("DASHBOARD_USER_HEADER"))
    data = Data(a.settings, store=store, sink=sink, history_file=a.history, adapters_dir=a.adapters, days=a.days,
                cache_dir=_env("DASHBOARD_CACHE"))
    return data, auth


def parser():
    p = argparse.ArgumentParser(prog="onedoorai dashboard", description="The read-only OneDoorAI dashboard")
    p.add_argument("--settings", default=_env("DASHBOARD_SETTINGS", "settings"))
    p.add_argument("--history", default=_env("DASHBOARD_HISTORY"))
    p.add_argument("--adapters", default=_env("DASHBOARD_ADAPTERS", "adapters"))
    p.add_argument("--store", default=_env("EVIDENCE_STORE", "none"))
    p.add_argument("--sink", default=_env("COST_SINK", "none"))
    p.add_argument("--max-bytes", type=int, default=int(_env("DASHBOARD_MAX_BYTES", DEFAULT_MAX_BYTES)))
    p.add_argument("--days", type=int, default=int(_env("DASHBOARD_DAYS", "90")))
    p.add_argument("--host", default=_env("DASHBOARD_HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(_env("DASHBOARD_PORT", _env("PORT", "8080"))))
    p.add_argument("--auth", default=_env("DASHBOARD_AUTH", "none"))
    p.add_argument("--no-view", action="store_true", default=_env("DASHBOARD_VIEW", "on") == "off")
    p.add_argument("--check", action="store_true", help="check the settings and stop (no server)")
    return p


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["history"]:
        from .history import main as history

        return history(argv[1:])
    a = parser().parse_args(argv)
    try:
        data, auth = build(a)
    except Exception as e:
        print(f"onedoorai dashboard: {e}", file=sys.stderr)
        return 2
    try:
        rate = float(_env("DASHBOARD_GBP_PER_USD")) if _env("DASHBOARD_GBP_PER_USD") else None
    except ValueError:
        print("onedoorai dashboard: DASHBOARD_GBP_PER_USD is a number", file=sys.stderr)
        return 2
    if a.check:
        print(f"onedoorai dashboard: auth {auth.mode}, store {a.store}, sink {a.sink}, settings {a.settings}")
        return 0
    try:
        import uvicorn

        from .app import create_app
    except ImportError as e:
        print(f"onedoorai dashboard needs onedoorai[dashboard] ({e.name} is not installed)", file=sys.stderr)
        return 2
    app = create_app(data, auth, gbp_per_usd=rate, view=not a.no_view, help_contact=_env("DASHBOARD_HELP_CONTACT"))
    if _env("DASHBOARD_WARM", "on") != "off" and data.store is not None:
        data.warm()
    # proxy_headers off: the client's address is the connection's own (the proxy's, in proxy mode), never a header's
    uvicorn.run(app, host=a.host, port=a.port, proxy_headers=False, server_header=False, log_level="info")
    return 0
