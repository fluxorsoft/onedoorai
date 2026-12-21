"""Azure Blob Storage: the evidence store of the Azure edition. Write-once. Standard library only: the calls carry a
bearer token from the door's or the runner's managed identity (adapters/_azure.py).

  https://<account>.blob.core.windows.net/<container>/<prefix>/<alias>/<run id>/<file>

put() sends every blob with `If-None-Match: *`, so Blob Storage itself refuses a blob that is already there (409
BlobAlreadyExists, or 412 ConditionNotMet): put() raises EvidenceExists and nothing is replaced. A blob held by an
immutability policy is refused too (409 BlobImmutableDueToPolicy), so it counts as already stored.

Retention is set on the container, never per blob: a time-based immutability policy with version-level immutability,
locked by the platform (clouds/azure). Then no stored blob can be deleted or changed before its retention ends, by
anyone, the subscription owner included.

log_dir() is a local folder, as for the other stores: Inspect writes its .eval files there and the gate then put()s
them, so every stored file went through the one write-once path.

Settings: `account` (EVIDENCE_ACCOUNT: the storage account's name or its blob URL), `container` (EVIDENCE_CONTAINER,
default evidence; `bucket` is taken as the container, as the admin record and the key desk pass AUDIT_BUCKET), `prefix`
(default evidence). The identity needs Storage Blob Data Contributor on the container; the
dashboard reads with Storage Blob Data Reader.
"""
import os
import re
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET

from ...core.adapters import AdapterError, EvidenceExists, EvidenceRef
from .._azure import STORAGE, AzureError, TokenSource, call

VERSION = "2023-11-03"  # the Blob service REST version these calls are written for
EXISTS = {"BlobAlreadyExists", "ConditionNotMet", "BlobImmutableDueToPolicy"}


def account_url(account):
    """The blob endpoint for an account name or URL."""
    account = (account or "").strip().rstrip("/")
    if account.startswith(("https://", "http://")):
        return account
    if not re.fullmatch(r"[a-z0-9]{3,24}", account):
        raise ValueError(f"'{account}' is not a storage account name (3 to 24 lower-case letters and digits) or URL")
    return f"https://{account}.blob.core.windows.net"


class AzureBlob:
    name = "azure-blob"
    cloud = "azure"

    def __init__(self, account=None, container=None, prefix="evidence", http=None, staging=None, tokens=None,
                 environ=None, bucket=None):
        env = os.environ if environ is None else environ
        account = account or env.get("EVIDENCE_ACCOUNT")
        if not account:
            raise ValueError("the evidence storage account is needed (EVIDENCE_ACCOUNT)")
        self.endpoint = account_url(account)
        # bucket: the container's name, as the admin record and the key desk name a store's place (AUDIT_BUCKET)
        self.container = container or bucket or env.get("EVIDENCE_CONTAINER") or "evidence"
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){2,62}", self.container):
            raise ValueError(f"'{self.container}' is not a container name")
        self.prefix = prefix.strip("/")
        self._http = http
        self._tokens = tokens or TokenSource(environ=env, http=http)
        self.staging = staging or tempfile.mkdtemp(prefix="onedoorai-evidence-")

    # ---- requests -----------------------------------------------------------------------------------------------------
    def _url(self, blob="", query=None):
        url = f"{self.endpoint}/{self.container}" + (f"/{urllib.parse.quote(blob, safe='-_.~/')}" if blob else "")
        return url + ("?" + urllib.parse.urlencode(query) if query else "")

    def _call(self, method, blob="", query=None, body=None, extra=None):
        headers = {"x-ms-version": VERSION, **(extra or {})}
        return call(method, self._url(blob, query), resource=STORAGE, tokens=self._tokens, body=body, headers=headers,
                    http=self._http, raw=True)

    # ---- names --------------------------------------------------------------------------------------------------------
    def _blob(self, alias, run_id, file=""):
        for part, what in ((alias, "alias"), (run_id, "run id")):
            if not part or "/" in part or part in (".", ".."):
                raise ValueError(f"{what} '{part}' is not a plain name")
        return f"{self.prefix}/{alias}/{run_id}/{file}"

    def uri(self, alias, run_id, file=""):
        return f"{self.endpoint}/{self.container}/{self._blob(alias, run_id, file)}"

    # ---- the interface ------------------------------------------------------------------------------------------------
    def log_dir(self, alias, run_id):
        self._blob(alias, run_id)
        path = os.path.join(self.staging, alias, run_id)
        os.makedirs(path, exist_ok=True)
        return path

    def put(self, alias, run_id, files):
        for file, data in files.items():
            blob = self._blob(alias, run_id, file)
            data = data if isinstance(data, bytes) else str(data).encode()
            kind = "application/json" if file.endswith(".json") else "application/octet-stream"
            try:
                self._call("PUT", blob, body=data, extra={"x-ms-blob-type": "BlockBlob", "If-None-Match": "*",
                                                          "content-type": kind})
            except AzureError as e:
                if e.status in (409, 412) and (e.code in EXISTS or e.status == 412):
                    raise EvidenceExists(f"{self.uri(alias, run_id, file)} is already stored; evidence is never replaced") from None
                if e.status == 409:
                    raise AdapterError(f"{self.uri(alias, run_id, file)} could not be written ({e.code}); "
                                       "evidence is never replaced") from None
                raise
        return EvidenceRef(alias=alias, run_id=run_id, uri=self.uri(alias, run_id))

    def _names(self, prefix):
        marker = None
        while True:
            q = {"restype": "container", "comp": "list", "prefix": prefix}
            if marker:
                q["marker"] = marker
            body = self._call("GET", query=q)[1]
            root = ET.fromstring(body)
            for b in root.iter("Blob"):
                yield b.findtext("Name") or ""
            marker = root.findtext("NextMarker")
            if not marker:
                return

    def list(self, alias=None):
        prefix = f"{self.prefix}/{alias}/" if alias else f"{self.prefix}/"
        seen = set()
        for name in self._names(prefix):
            parts = name[len(self.prefix) + 1:].split("/")
            if len(parts) >= 3 and parts[2] and (parts[0], parts[1]) not in seen:
                seen.add((parts[0], parts[1]))
                yield EvidenceRef(alias=parts[0], run_id=parts[1], uri=self.uri(parts[0], parts[1]))

    def get(self, uri):
        base = f"{self.endpoint}/{self.container}/"
        if not uri.startswith(base):
            raise ValueError(f"{uri} is not in this store's container")
        blob = urllib.parse.unquote(uri[len(base):])
        if not blob.startswith(self.prefix + "/") or "/../" in f"/{blob}/":
            raise ValueError(f"{uri} is not in this store's evidence")
        return self._call("GET", blob)[1]

    def write_once_check(self):
        """Whether the container refuses a second conditional PUT of one name: writes a small probe blob twice under
        <prefix>/.write-once-check/. True: the second was refused. The probe stays (the policy keeps it)."""
        import secrets
        blob = f"{self.prefix}/.write-once-check/{secrets.token_hex(8)}.json"
        extra = {"x-ms-blob-type": "BlockBlob", "If-None-Match": "*", "content-type": "application/json"}
        self._call("PUT", blob, body=b"{}", extra=extra)
        try:
            self._call("PUT", blob, body=b"{}", extra=extra)
        except AzureError as e:
            if e.status in (409, 412):
                return True
            raise
        return False
