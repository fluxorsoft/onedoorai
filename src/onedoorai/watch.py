"""The Azure edition's door watcher: region 2's job that points door.<domain> at the region whose door answers.

Azure has no failover between private load balancers in two regions, so (as Route 53's failover records on AWS) the
address fails over in DNS: the private zone's A record `door` holds region 1's environment address while region 1's door
answers, and region 2's when it has failed twice in a row and region 2's answers. When region 1's door answers again the
record goes back. The job runs every minute (a Container Apps schedule) and checks a few times in each run.

    python -m onedoorai.watch            one run (the job)

Settings (environment):
    WATCH_HOST        door.<domain>: the name the doors' certificate carries (sent as SNI and Host)
    WATCH_PRIMARY     region 1's environment address        WATCH_SECOND    region 2's
    WATCH_RECORD      the A record's Azure resource ID (.../privateDnsZones/<domain>/A/door)
    WATCH_CHECKS      checks per run (default 3)            WATCH_PAUSE     seconds between them (default 15)
    LLM_CA_PEM        the platform's certificate authority (the doors' certificate is checked against it)
    AZURE_CLIENT_ID   the watcher's own identity (Contributor on that private DNS zone only)
"""

import http.client
import json
import os
import socket
import ssl
import sys
import time

from onedoorai.adapters._azure import MANAGEMENT, TokenSource, call, endpoint

API = "2024-06-01"
PATH = "/health/liveliness"


def _context(ca_pem):
    ctx = ssl.create_default_context(cadata=ca_pem) if ca_pem else ssl.create_default_context()
    return ctx


def probe(address, host, ca_pem=None, timeout=5):
    """True when the door at `address` answers its liveness check as `host` (TLS checked against the CA)."""
    ctx = _context(ca_pem)
    try:
        with socket.create_connection((address, 443), timeout=timeout) as raw:
            with ctx.wrap_socket(raw, server_hostname=host) as tls:
                conn = http.client.HTTPConnection(host, timeout=timeout)
                conn.sock = tls
                conn.request("GET", PATH, headers={"Host": host})
                return conn.getresponse().status == 200
    except (OSError, ssl.SSLError, http.client.HTTPException):
        return False


def current(record, tokens, http=None):
    """The address the record holds now."""
    url = f"{endpoint('management', MANAGEMENT)}{record}?api-version={API}"
    got = call("GET", url, resource=MANAGEMENT, tokens=tokens, http=http)[1]
    rows = (got.get("properties") or {}).get("aRecords") or []
    return rows[0]["ipv4Address"] if rows else None


def point(record, address, tokens, http=None, ttl=60):
    url = f"{endpoint('management', MANAGEMENT)}{record}?api-version={API}"
    body = {"properties": {"ttl": ttl, "aRecords": [{"ipv4Address": address}]}}
    call("PATCH", url, resource=MANAGEMENT, tokens=tokens, body=body, http=http)


def decide(primary_results, second_ok):
    """Where the record should point: 'second' when region 1 failed its last two checks and region 2 answers, 'primary'
    when region 1 answered its last check, else None (leave it)."""
    if primary_results and primary_results[-1]:
        return "primary"
    if len(primary_results) >= 2 and not any(primary_results[-2:]) and second_ok:
        return "second"
    return None


def run(environ=None, probe_fn=probe, tokens=None, http=None, sleep=time.sleep, out=None):
    env = os.environ if environ is None else environ
    out = out or sys.stdout
    host, record = env["WATCH_HOST"], env["WATCH_RECORD"]
    places = {"primary": env["WATCH_PRIMARY"], "second": env["WATCH_SECOND"]}
    ca = env.get("LLM_CA_PEM") or None
    checks, pause = int(env.get("WATCH_CHECKS", "3")), float(env.get("WATCH_PAUSE", "15"))
    tokens = tokens or TokenSource(environ=env, http=http)
    results, changed = [], None
    for i in range(checks):
        if i:
            sleep(pause)
        results.append(probe_fn(places["primary"], host, ca))
        want = decide(results, probe_fn(places["second"], host, ca) if not results[-1] else True)
        if want is None:
            continue
        now = current(record, tokens, http)
        if now != places[want]:
            point(record, places[want], tokens, http)
            changed = want
    pointing = current(record, tokens, http)
    line = {"message": "door watch", "primary": results[-1] if results else None,
            "pointing": next((k for k, a in places.items() if a == pointing), pointing),
            "level": "failover" if changed == "second" else ("failback" if changed == "primary" else "ok")}
    out.write(json.dumps(line) + "\n")
    out.flush()
    return line


def main(argv=None):
    run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
