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
