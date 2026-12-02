"""BigQuery: the cost sink of the Google Cloud edition, through Cloud Logging (as in 1.1).

write(): one JSON line on stdout, {"severity", "message": "llm usage", "llm_usage": record}, exactly the usage record's
line (onedoorai.litellm.usage). Cloud Run gives it to Cloud Logging; the platform's log sink copies it to the usage
dataset in BigQuery. Nothing is called in the request path.

query(): the records back, for the gate and the dashboard, from <usage dataset>.run_googleapis_com_stdout, with the
reader's own identity (BigQuery job user, and data viewer on the dataset). Filters are query parameters, never pasted in.
Each record comes back with `_at`, the log entry's time (ISO 8601, UTC; since 1.1.4).

The table is partitioned by day (the log sink's partitioned tables), so a query with `since` reads only those days.
`max_bytes` (or USAGE_MAX_BYTES; since 1.1.4, unset by default) caps the bytes one query may bill: BigQuery refuses a
query that would read more, and bills nothing for it. The dashboard sets it.
"""
import json
import os
import sys

from .. import _google

SQL = """
SELECT TO_JSON_STRING(jsonPayload.llm_usage) AS record, FORMAT_TIMESTAMP('%Y-%m-%dT%H:%M:%E6SZ', timestamp) AS written_at
FROM `{dataset}.run_googleapis_com_stdout`
WHERE jsonPayload.llm_usage IS NOT NULL
  AND (@team IS NULL OR jsonPayload.llm_usage.team = @team)
  AND (@task_prefix IS NULL OR STARTS_WITH(jsonPayload.llm_usage.task, @task_prefix))
  AND (@since IS NULL OR timestamp >= TIMESTAMP(@since))
ORDER BY timestamp
LIMIT {limit}
"""


AGG_SQL = {
    # refusals by team and filter: a refused call (ok false) that a filter named, or the guardrail could not be asked (503)
    "refusals": """
WITH r AS (
  SELECT TO_JSON_STRING(jsonPayload.llm_usage) AS j FROM `{dataset}.run_googleapis_com_stdout`
  WHERE jsonPayload.llm_usage IS NOT NULL
    AND (@team IS NULL OR jsonPayload.llm_usage.team = @team)
    AND (@since IS NULL OR timestamp >= TIMESTAMP(@since))
), f AS (
  SELECT IFNULL(JSON_VALUE(j, '$.team'), 'unknown') AS team, JSON_VALUE_ARRAY(j, '$.filters') AS fs,
         JSON_VALUE(j, '$.error_code') AS code
  FROM r WHERE JSON_VALUE(j, '$.ok') = 'false'
)
SELECT team, filter_name, COUNT(*) AS calls
FROM f, UNNEST(IF(ARRAY_LENGTH(IFNULL(fs, [])) > 0, fs, ['guardrail_unavailable'])) AS filter_name
WHERE ARRAY_LENGTH(IFNULL(fs, [])) > 0 OR code = '503'
GROUP BY team, filter_name
""",
    # the cost of each eval run's calls, by the task id's first part (the eval id), for quality per pound
    "by_task_prefix": """
WITH r AS (
  SELECT TO_JSON_STRING(jsonPayload.llm_usage) AS j FROM `{dataset}.run_googleapis_com_stdout`
  WHERE jsonPayload.llm_usage IS NOT NULL
    AND (@team IS NULL OR jsonPayload.llm_usage.team = @team)
    AND (@since IS NULL OR timestamp >= TIMESTAMP(@since))
), t AS (
  SELECT SPLIT(JSON_VALUE(j, '$.task'), '.')[SAFE_OFFSET(0)] AS prefix, SAFE_CAST(JSON_VALUE(j, '$.cost_usd') AS FLOAT64) AS cost,
         JSON_VALUE(j, '$.usage_known') = 'false' AS unknown_usage, JSON_VALUE(j, '$.cloud') AS cloud
  FROM r WHERE IFNULL(JSON_VALUE(j, '$.task'), '') != ''
)
SELECT prefix, COUNT(*) AS calls, SUM(IF(cost IS NULL OR IFNULL(unknown_usage, FALSE), 0, cost)) AS cost_usd,
       COUNTIF(cost IS NULL OR IFNULL(unknown_usage, FALSE)) AS unknown, ARRAY_AGG(DISTINCT cloud IGNORE NULLS) AS clouds
FROM t WHERE IFNULL(prefix, '') != '' AND (IFNULL(ARRAY_LENGTH(@prefixes), 0) = 0 OR prefix IN UNNEST(@prefixes))
GROUP BY prefix
""",
}


class BigQuery:
    name = "bigquery"
    cloud = "gcp"  # the cloud it belongs to (shown by the dashboard; None: any cloud)

    def __init__(self, dataset=None, endpoint=None, http=None, token=None, out=None, limit=100000, max_bytes=None):
        self.dataset = dataset or os.environ.get("USAGE_DATASET")  # project.dataset
        self.endpoint = (endpoint or "https://bigquery.googleapis.com").rstrip("/")
        self._http = _google.authed(http or _google.request, token or _google.token)
        self.out = out
        self.limit = int(limit)
        cap = max_bytes if max_bytes is not None else os.environ.get("USAGE_MAX_BYTES")
        self.max_bytes = int(cap) if cap not in (None, "") else None

    def write(self, record):
        line = {"severity": "INFO" if record.get("ok", True) else "ERROR", "message": "llm usage", "llm_usage": dict(record)}
        print(json.dumps(line), file=self.out or sys.stdout, flush=True)

    def aggregate(self, kind, *, team=None, since=None, prefixes=None):
        """Optional (1.1.4): the usage records added up in the query, so a page over a million records reads a small
        answer (live test: adding up 100,000 records in Python took over 3 s). kind "refusals": [{team, filter, calls}];
        "by_task_prefix": [{prefix, calls, cost_usd, unknown, clouds}], only for `prefixes` when given (the eval ids a page
        shows). Same filters and byte cap as query()."""
        if kind not in AGG_SQL:
            raise ValueError(f"no aggregate '{kind}'")
        if not self.dataset or "." not in self.dataset:
            raise ValueError("the usage dataset is project.dataset (USAGE_DATASET)")
        project = self.dataset.split(".")[0]
        params = [{"name": n, "parameterType": {"type": "STRING"}, "parameterValue": {"value": v}}
                  for n, v in (("team", team), ("since", since))]
        if kind == "by_task_prefix":
            params.append({"name": "prefixes", "parameterType": {"type": "ARRAY", "arrayType": {"type": "STRING"}},
                           "parameterValue": {"arrayValues": [{"value": p} for p in (prefixes or [])]}})
        body = {"query": AGG_SQL[kind].format(dataset=self.dataset), "useLegacySql": False, "timeoutMs": 60000,
                "parameterMode": "NAMED", "queryParameters": params}
        if self.max_bytes:
            body["maximumBytesBilled"] = str(self.max_bytes)
        answer = json.loads(self._http("POST", f"{self.endpoint}/bigquery/v2/projects/{project}/queries", body, timeout=90)[1])
        if not answer.get("jobComplete", True):
            raise TimeoutError("the usage query did not finish in 60 s")
        names = [f["name"] for f in (answer.get("schema") or {}).get("fields", [])]
        out = []
        for row in answer.get("rows", []):
            v = {n: c.get("v") for n, c in zip(names, row["f"])}
            if kind == "refusals":
                out.append({"team": v.get("team"), "filter": v.get("filter_name"), "calls": int(v.get("calls") or 0)})
            else:
                out.append({"prefix": v.get("prefix"), "calls": int(v.get("calls") or 0), "cost_usd": float(v.get("cost_usd") or 0),
                            "unknown": int(v.get("unknown") or 0), "clouds": sorted(c["v"] for c in (v.get("clouds") or []))})
        return out

    def query(self, *, team=None, task_prefix=None, since=None):
        if not self.dataset or "." not in self.dataset:
            raise ValueError("the usage dataset is project.dataset (USAGE_DATASET)")
        project = self.dataset.split(".")[0]
        params = [{"name": n, "parameterType": {"type": "STRING"}, "parameterValue": {"value": v}}
                  for n, v in (("team", team), ("task_prefix", task_prefix), ("since", since))]
        body = {"query": SQL.format(dataset=self.dataset, limit=self.limit), "useLegacySql": False, "timeoutMs": 60000,
                "parameterMode": "NAMED", "queryParameters": params}
        if self.max_bytes:
            body["maximumBytesBilled"] = str(self.max_bytes)
        answer = json.loads(self._http("POST", f"{self.endpoint}/bigquery/v2/projects/{project}/queries", body, timeout=90)[1])
        if not answer.get("jobComplete", True):
            raise TimeoutError("the usage query did not finish in 60 s")
        for row in answer.get("rows", []):
            record = json.loads(row["f"][0]["v"])
            if len(row["f"]) > 1:
                record["_at"] = row["f"][1]["v"]
            yield record
