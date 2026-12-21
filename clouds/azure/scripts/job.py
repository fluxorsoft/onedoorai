"""Runs one execution of a Container Apps job with some settings changed (the runner with another MODE), waits for it,
and prints its log lines that match. What `aws ecs run-task --overrides` does on AWS: Azure's job start takes a whole
container, so the job's own container is read, its settings changed, and sent back as this execution's.

    python3 clouds/azure/scripts/job.py <resource group> <job> [NAME=VALUE ...] [--grep TEXT] [--wait MINUTES]

Every az call names the subscription (AZURE_SUBSCRIPTION_ID). Exit: 0 the execution succeeded, 1 it failed, 2 it did
not finish or could not be started. With --grep, the lines are read from Log Analytics (LOG_WORKSPACE: its customer
ID), which has them a few minutes after the end.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

API = "2024-03-01"


def az(*args, parse=True):
    sub = os.environ["AZURE_SUBSCRIPTION_ID"]
    out = subprocess.run([shutil.which("az") or "az", *args, "--subscription", sub, "-o", "json"],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out) if parse and out.strip() else out


def say(**kv):
    print(json.dumps({"message": "job", **kv}), flush=True)


def body_of(job, changes):
    """The execution's template: the job's own container with `changes` laid over its settings."""
    t = job["properties"]["template"]
    c = dict(t["containers"][0])
    env = [e for e in c.get("env") or [] if e["name"] not in changes]
    c["env"] = env + [{"name": k, "value": v} for k, v in changes.items()]
    return {"containers": [c], **({"initContainers": t["initContainers"]} if t.get("initContainers") else {})}


def start(group, name, changes):
    job = az("containerapp", "job", "show", "-g", group, "-n", name)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(body_of(job, changes), f)
    try:
        got = az("rest", "--method", "post", "--uri", f"https://management.azure.com{job['id']}/start?api-version={API}",
                 "--body", "@" + f.name)
    finally:
        os.unlink(f.name)
    return job["id"], got["name"]


def wait(job_id, execution, minutes):
    status = None
    for _ in range(int(minutes * 6)):
        got = az("rest", "--method", "get", "--uri",
                 f"https://management.azure.com{job_id}/executions/{execution}?api-version={API}")
        status = (got.get("properties") or {}).get("status")
        if status in ("Succeeded", "Failed", "Stopped", "Degraded"):
            return status
        time.sleep(10)
    return status


def lines(execution, text, workspace, tries=20):
    """The execution's console lines that hold `text` (Log Analytics has them a few minutes after the end)."""
    q = (f"ContainerAppConsoleLogs_CL | where ContainerGroupName_s startswith '{execution}' "
         f"| where Log_s has '{text}' | order by TimeGenerated asc | project Log_s")
    for _ in range(tries):
        got = query(workspace, q)
        if got:
            return got
        time.sleep(30)
    return []


def query(workspace, q):
    """Log Analytics rows (Log_s) over its REST API, the query in a body file: on Windows az runs through cmd.exe, which
    takes the query's | as its own (live test 2026-12-20)."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump({"query": q}, f)
    try:
        got = az("rest", "--method", "post", "--resource", "https://api.loganalytics.io",
                 "--uri", f"https://api.loganalytics.io/v1/workspaces/{workspace}/query", "--body", "@" + f.name)
    finally:
        os.unlink(f.name)
    table = (got or {}).get("tables") or [{"columns": [], "rows": []}]
    names = [c["name"] for c in table[0]["columns"]]
    return [r[names.index("Log_s")] for r in table[0]["rows"]] if "Log_s" in names else []


def main(argv):
    args, grep, minutes = [], None, 60
    it = iter(argv)
    for a in it:
        if a == "--grep":
            grep = next(it)
        elif a == "--wait":
            minutes = float(next(it))
        else:
            args.append(a)
    if len(args) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    group, name, changes = args[0], args[1], dict(a.split("=", 1) for a in args[2:])
    job_id, execution = start(group, name, changes)
    say(step="started", job=name, execution=execution, mode=changes.get("MODE", ""))
    status = wait(job_id, execution, minutes)
    say(step="ended", job=name, execution=execution, status=status)
    if grep and os.environ.get("LOG_WORKSPACE"):
        for line in lines(execution, grep, os.environ["LOG_WORKSPACE"]):
            print(line, flush=True)
    return {"Succeeded": 0, "Failed": 1}.get(status, 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
