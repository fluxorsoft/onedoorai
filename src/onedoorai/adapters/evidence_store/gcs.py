"""Cloud Storage: the evidence store of the Google Cloud edition. Write-once.

  gs://<bucket>/<prefix>/<alias>/<run id>/<file>          .eval logs and evidence.json of one gate run

put() writes each object with ifGenerationMatch=0, so Cloud Storage itself refuses an object that is already there
(412): put() raises EvidenceExists and nothing is replaced. The bucket (Terraform, clouds/gcp/platform, `eval_gate`) has a
retention policy, so no stored object can be deleted or changed before it ends, and the runner may only create and read
objects (no delete, so no overwrite either).

log_dir() is a local folder: Inspect writes its .eval files there and the gate then put()s them, so every file in the
store went through the one write-once path (and Inspect needs no Cloud Storage library).
"""
import json
import os
import tempfile
import urllib.parse

from ...core.adapters import EvidenceExists, EvidenceRef
from .. import _google


class CloudStorage:
    name = "gcs"
    cloud = "gcp"  # the cloud it belongs to (shown by the dashboard; None: any cloud)

    def __init__(self, bucket=None, prefix="evidence", endpoint=None, http=None, token=None, staging=None):
        self.bucket = bucket or os.environ.get("EVIDENCE_BUCKET")
        if not self.bucket:
            raise ValueError("the evidence bucket is needed (EVIDENCE_BUCKET)")
        self.prefix = prefix.strip("/")
        self.endpoint = (endpoint or os.environ.get("STORAGE_ENDPOINT") or "https://storage.googleapis.com").rstrip("/")
        self._http = _google.authed(http or _google.request, token or _google.token)
        self.staging = staging or tempfile.mkdtemp(prefix="onedoorai-evidence-")

    def _name(self, alias, run_id, file=""):
        return f"{self.prefix}/{alias}/{run_id}/{file}"

    def uri(self, alias, run_id, file=""):
        return f"gs://{self.bucket}/{self._name(alias, run_id, file)}"

    def log_dir(self, alias, run_id):
        path = os.path.join(self.staging, alias, run_id)
        os.makedirs(path, exist_ok=True)
        return path

    def put(self, alias, run_id, files):
        for file, data in files.items():
            name = urllib.parse.quote(self._name(alias, run_id, file), safe="")
            url = f"{self.endpoint}/upload/storage/v1/b/{self.bucket}/o?uploadType=media&name={name}&ifGenerationMatch=0"
            try:
                self._http("POST", url, data if isinstance(data, bytes) else data.encode(),
                           {"Content-Type": "application/json" if file.endswith(".json") else "application/octet-stream"})
            except _google.HttpError as e:
                if e.code == 412:
                    raise EvidenceExists(f"{self.uri(alias, run_id, file)} is already stored; evidence is never replaced") from None
                raise
        return EvidenceRef(alias=alias, run_id=run_id, uri=self.uri(alias, run_id))

    def list(self, alias=None):
        prefix = f"{self.prefix}/{alias}/" if alias else f"{self.prefix}/"
        seen, page = set(), None
        while True:
            q = {"prefix": prefix, "fields": "items(name),nextPageToken"}
            if page:
                q["pageToken"] = page
            answer = json.loads(self._http("GET", f"{self.endpoint}/storage/v1/b/{self.bucket}/o?{urllib.parse.urlencode(q)}")[1])
            for item in answer.get("items", []):
                parts = item["name"][len(self.prefix) + 1:].split("/")
                if len(parts) >= 3 and (parts[0], parts[1]) not in seen:
                    seen.add((parts[0], parts[1]))
                    yield EvidenceRef(alias=parts[0], run_id=parts[1], uri=self.uri(parts[0], parts[1]))
            page = answer.get("nextPageToken")
            if not page:
                return

    def get(self, uri):
        bucket, _, name = uri.removeprefix("gs://").partition("/")
        if bucket != self.bucket:
            raise ValueError(f"{uri} is not in this store's bucket")
        return self._http("GET", f"{self.endpoint}/storage/v1/b/{bucket}/o/{urllib.parse.quote(name, safe='')}?alt=media")[1]
