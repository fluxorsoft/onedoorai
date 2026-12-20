"""The price check: the gateway's own cost figures against the cloud's bill, for the last full week.

  onedoorai pricecheck --usage <project.dataset> --billing <project.dataset.table> [--above 10]     (Google Cloud)
  onedoorai pricecheck --cloud aws [--above 10]                                                       (AWS)
  onedoorai pricecheck --cloud azure [--above 10]                                                     (Azure)

Google Cloud: per team project, the usage record in BigQuery against the billing export. AWS: the account's Amazon
Bedrock cost in Cost Explorer (usage only, before credits) against the usage records in PostgreSQL (COST_SINK_DSN, the
read-only user); one line for the account, since every team's calls are made by the door's own role. Cost Explorer
lags about a day: use the last full week. Azure: the Azure OpenAI resources' cost in Cost Management (AZURE_COST_SCOPE,
the resource group that holds them, and AZURE_OPENAI_RESOURCE_IDS, their ids as JSON; actual cost in USD, before
credits) against the same usage records; one line for the subscription. The runner's identity reads costs with Cost
Management Reader on that resource group.

Writes one line per project: {"message": "llm price check", "project", "gateway_usd", "billed_usd", "difference_percent", "level"}.
level is "drift" when the two differ by more than --above per cent, else "ok". The bill counts every Vertex AI use in the
project, including uses that do not pass the gateway (RAG Engine's own embeddings, for example), so a team that uses those
will always differ: the line says so, and the alert is for a change, not a perfect match.
"""
import json
import os
import sys
import urllib.request

GATEWAY = """
SELECT jsonPayload.llm_usage.project AS project, SUM(jsonPayload.llm_usage.cost_usd) AS usd
FROM `{usage}.run_googleapis_com_stdout`
WHERE jsonPayload.llm_usage.ok AND timestamp >= {start}
  AND timestamp < {end}
GROUP BY project
"""
BILLED = """
SELECT project.id AS project, SUM(cost / IFNULL(NULLIF(currency_conversion_rate, 0), 1)) AS usd
FROM `{billing}`
WHERE service.description = 'Vertex AI' AND project.id IN UNNEST(@projects)
  AND usage_start_time >= {start}
  AND usage_start_time < {end}
GROUP BY project
"""


WINDOWS = {  # last_week: the last full week (Monday to Sunday); last_day: the last 24 hours, for a first test
    "last_week": (f"TIMESTAMP(DATE_SUB(DATE_TRUNC(CURRENT_DATE(), WEEK(MONDAY)), INTERVAL 7 DAY))", "TIMESTAMP(DATE_TRUNC(CURRENT_DATE(), WEEK(MONDAY)))"),
    "last_day": ("TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR)", "CURRENT_TIMESTAMP()"),
}


def compare(gateway, billed, above=10.0):
    """gateway, billed: {project: usd}. One line per project the gateway used."""
    out = []
    for project in sorted(gateway):
        g, b = float(gateway[project] or 0), float(billed.get(project) or 0)
        diff = 0.0 if g == b else round(100 * abs(b - g) / max(g, b), 1)
        out.append({"message": "llm price check", "project": project, "gateway_usd": round(g, 4), "billed_usd": round(b, 4),
                    "difference_percent": diff, "level": "drift" if diff > above else "ok",
                    "severity": "WARNING" if diff > above else "INFO"})
    return out


def _token():
    r = urllib.request.Request("http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
                               headers={"Metadata-Flavor": "Google"})
    return json.load(urllib.request.urlopen(r, timeout=10))["access_token"]


def query(project, sql, params=None, token=_token):
    body = {"query": sql, "useLegacySql": False, "timeoutMs": 60000}
    if params:
        body["queryParameters"] = params
    r = urllib.request.Request(f"https://bigquery.googleapis.com/bigquery/v2/projects/{project}/queries", json.dumps(body).encode(),
                               {"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
    a = json.load(urllib.request.urlopen(r, timeout=90))
    return {row["f"][0]["v"]: float(row["f"][1]["v"] or 0) for row in a.get("rows", [])}


# ---- AWS ------------------------------------------------------------------------------------------------------------------
def _aws_window(window, today=None):
    """(start, end) dates, end exclusive, as Cost Explorer takes them."""
    import datetime
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    if window == "last_day":
        return today - datetime.timedelta(days=1), today
    monday = today - datetime.timedelta(days=today.weekday())
    return monday - datetime.timedelta(days=7), monday


def aws_gateway(dsn, start, end, connect=None):
    """The door's own cost of its successful calls in the window, from the usage records."""
    if connect is None:
        import psycopg
        connect = psycopg.connect
    with connect(dsn) as c, c.cursor() as cur:
        cur.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE ok AND at >= %s AND at < %s",
                    (start.isoformat(), end.isoformat()))
        return float(cur.fetchone()[0] or 0)


def aws_billed(start, end, call=None):
    """Amazon Bedrock's cost in the window (record type Usage: before credits and refunds), from Cost Explorer."""
    if call is None:
        from .adapters._aws import CredentialSource, json_call
        creds = CredentialSource()
        call = lambda payload: json_call("ce", "AWSInsightsIndexService.GetCostAndUsage", payload,  # noqa: E731
                                         region="us-east-1", credentials=creds)
    got = call({"TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()}, "Granularity": "DAILY",
                "Metrics": ["UnblendedCost"],
                "Filter": {"And": [{"Dimensions": {"Key": "SERVICE", "Values": ["Amazon Bedrock"]}},
                                   {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Usage"]}}]}})
    return sum(float(d["Total"]["UnblendedCost"]["Amount"]) for d in got.get("ResultsByTime", []))


def main_aws(above, window, dsn=None, gateway=aws_gateway, billed=aws_billed):
    start, end = _aws_window(window)
    g = gateway(dsn or os.environ.get("COST_SINK_DSN") or os.environ["USAGE_READER_DSN"], start, end)
    if not g:
        return [{"message": "llm price check", "level": "ok", "why": f"no gateway use in the window ({window})"}]
    return compare({"account": g}, {"account": billed(start, end)}, above)


# ---- Azure ----------------------------------------------------------------------------------------------------------------
def azure_billed(start, end, call=None, environ=None):
    """The Azure OpenAI resources' actual cost in USD in the window, from Cost Management's query API."""
    env = os.environ if environ is None else environ
    scope = env["AZURE_COST_SCOPE"].strip("/")
    ids = [i.lower() for i in json.loads(env.get("AZURE_OPENAI_RESOURCE_IDS") or "[]")]
    if not ids:
        raise ValueError("AZURE_OPENAI_RESOURCE_IDS names no resource")
    if call is None:
        from .adapters._azure import MANAGEMENT, TokenSource, call as azure_call
        tokens = TokenSource(environ=env)
        url = f"{MANAGEMENT}/{scope}/providers/Microsoft.CostManagement/query?api-version=2023-11-01"
        call = lambda body: azure_call("POST", url, resource=MANAGEMENT, tokens=tokens, body=body)[1]  # noqa: E731
    got = call({"type": "ActualCost", "timeframe": "Custom",
                "timePeriod": {"from": f"{start.isoformat()}T00:00:00Z", "to": f"{end.isoformat()}T00:00:00Z"},
                "dataset": {"granularity": "None", "aggregation": {"total": {"name": "CostUSD", "function": "Sum"}},
                            "filter": {"dimensions": {"name": "ResourceId", "operator": "In", "values": ids}}}})
    props = got.get("properties") or {}
    cols = [c.get("name") for c in props.get("columns") or []]
    if "total" not in cols:
        return 0.0
    return sum(float(r[cols.index("total")] or 0) for r in props.get("rows") or [])


def main_azure(above, window, dsn=None, gateway=aws_gateway, billed=azure_billed):
    # the window excludes the last day: Cost Management's figures for it are not complete
    start, end = _aws_window(window)
    g = gateway(dsn or os.environ.get("COST_SINK_DSN") or os.environ["USAGE_READER_DSN"], start, end)
    if not g:
        return [{"message": "llm price check", "level": "ok", "why": f"no gateway use in the window ({window})"}]
    return compare({"subscription": g}, {"subscription": billed(start, end)}, above)


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="onedoorai pricecheck")
    p.add_argument("--cloud", choices=["google", "aws", "azure"], default=os.environ.get("PRICE_CHECK_CLOUD", "google"))
    p.add_argument("--usage", help="Google Cloud: the usage dataset, project.dataset")
    p.add_argument("--billing", help="Google Cloud: the billing export table, project.dataset.table")
    p.add_argument("--above", type=float, default=float(os.environ.get("PRICE_CHECK_ABOVE", "10")))
    p.add_argument("--window", choices=sorted(WINDOWS), default=os.environ.get("PRICE_CHECK_WINDOW", "last_week"))
    a = p.parse_args(argv)
    if a.cloud in ("aws", "azure"):
        for line in (main_aws if a.cloud == "aws" else main_azure)(a.above, a.window):
            print(json.dumps(line), flush=True)
        return 0
    if not a.usage or not a.billing:
        p.error("--usage and --billing are needed on Google Cloud")
    project = a.usage.split(".")[0]
    start, end = WINDOWS[a.window]
    gateway = query(project, GATEWAY.format(usage=a.usage, start=start, end=end))
    if not gateway:
        print(json.dumps({"message": "llm price check", "level": "ok", "why": f"no gateway use in the window ({a.window})"}), flush=True)
        return 0
    billed = query(project, BILLED.format(billing=a.billing, start=start, end=end), [{"name": "projects", "parameterType": {"type": "ARRAY", "arrayType": {"type": "STRING"}},
                                                                "parameterValue": {"arrayValues": [{"value": p} for p in gateway]}}])
    for line in compare(gateway, billed, a.above):
        print(json.dumps(line), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
