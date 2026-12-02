"""S3-compatible storage: an evidence store for the open edition (SeaweedFS on the VM, Cloudflare R2, or any store that
honours a conditional PUT). Write-once. Standard library only: the request signing (AWS Signature Version 4) is our own,
tested on AWS's published examples (tests/test_s3.py).

  s3://<bucket>/<prefix>/<alias>/<run id>/<file>          .eval logs and evidence.json of one gate run

put() sends every object with `If-None-Match: *`, so the store itself refuses an object that is already there (412
Precondition Failed): put() raises EvidenceExists and nothing is replaced. Where two writers race for one name, at most
one succeeds; the other gets 412 (or 409, a write in progress), and is refused too. A store that ignores the header
would replace the object silently: use only stores that document conditional writes (SeaweedFS, Cloudflare R2, AWS S3),
and run the write-once check of docs/EVIDENCE-S3.md once on yours.

Retention is set on the bucket, never per object: S3 Object Lock with a default retention (SeaweedFS, AWS), or a bucket
lock rule (Cloudflare R2, which has no Object Lock headers). Then no stored object can be deleted or changed before its
retention ends, by anyone.

log_dir() is a local folder, as for the other stores: Inspect writes its .eval files there and the gate then put()s
them, so every stored file went through the one write-once path.

Settings: `bucket` (EVIDENCE_BUCKET), `endpoint` (EVIDENCE_S3_ENDPOINT, for example http://seaweedfs:8333 or
https://<account>.r2.cloudflarestorage.com), `region` (EVIDENCE_S3_REGION, default us-east-1; R2 uses auto), `prefix`.
Credentials are never settings: AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY from the environment, or the files named by
EVIDENCE_S3_ACCESS_KEY_FILE and EVIDENCE_S3_SECRET_KEY_FILE. Addresses are path-style (<endpoint>/<bucket>/<key>).
"""
import datetime
import hashlib
import hmac
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from ...core.adapters import AdapterError, EvidenceExists, EvidenceRef

EMPTY = hashlib.sha256(b"").hexdigest()


# ---- AWS Signature Version 4 ---------------------------------------------------------------------------------------------
def _quote(value, safe="-_.~"):
    return urllib.parse.quote(value, safe=safe)


def canonical_query(query):
    """The query string as SigV4 signs it: each name and value encoded, sorted by name then value."""
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    return "&".join(f"{_quote(k)}={_quote(v)}" for k, v in sorted(pairs))


def canonical_request(method, path, query, headers, payload_hash):
    """(canonical request, signed header names). Path segments are encoded once, as S3 wants (no double encoding)."""
    names = sorted(h.lower() for h in headers)
    values = {h.lower(): " ".join(str(v).strip().split()) for h, v in headers.items()}
    canon = "\n".join([method, _quote(urllib.parse.unquote(path) or "/", safe="-_.~/"), canonical_query(query),
                       "".join(f"{n}:{values[n]}\n" for n in names), ";".join(names), payload_hash])
    return canon, ";".join(names)


def signing_key(secret_key, date, region, service):
    key = ("AWS4" + secret_key).encode()
    for part in (date, region, service, "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return key


def authorization(method, url, headers, payload_hash, access_key, secret_key, region, service="s3"):
    """The Authorization header for a request whose headers already hold host and x-amz-date (and, for S3,
    x-amz-content-sha256). Every header given is signed."""
    u = urllib.parse.urlsplit(url)
    amz_date = next(v for k, v in headers.items() if k.lower() == "x-amz-date")
    scope = f"{amz_date[:8]}/{region}/{service}/aws4_request"
    canon, signed = canonical_request(method, u.path, u.query, headers, payload_hash)
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canon.encode()).hexdigest()])
    signature = hmac.new(signing_key(secret_key, amz_date[:8], region, service), to_sign.encode(), hashlib.sha256).hexdigest()
    return f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed}, Signature={signature}"


# ---- HTTP ---------------------------------------------------------------------------------------------------------------
class HttpError(Exception):
    def __init__(self, code, body=b""):
        super().__init__(f"HTTP {code}")
        self.code, self.body = code, body


def request(method, url, body=None, headers=None, timeout=60):
    """(status, bytes). Raises HttpError for a status of 400 or more."""
    r = urllib.request.Request(url, data=body, headers=dict(headers or {}), method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as a:
            return a.status, a.read()
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read()) from None


def _secret(env, file_env, environ):
    path = environ.get(file_env)
    if path:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return environ.get(env)


class S3:
    name = "s3"
    cloud = None  # any cloud: SeaweedFS on a VM, Cloudflare R2, or another S3-compatible store

    def __init__(self, bucket=None, endpoint=None, region=None, prefix="evidence", http=None, staging=None, clock=None,
                 environ=None):
        env = os.environ if environ is None else environ
        self.bucket = bucket or env.get("EVIDENCE_BUCKET")
        if not self.bucket:
            raise ValueError("the evidence bucket is needed (EVIDENCE_BUCKET)")
        self.endpoint = (endpoint or env.get("EVIDENCE_S3_ENDPOINT") or "").rstrip("/")
        if not self.endpoint.startswith(("http://", "https://")):
            raise ValueError("the S3 endpoint is needed, as http(s)://host[:port] (EVIDENCE_S3_ENDPOINT)")
        self.region = region or env.get("EVIDENCE_S3_REGION") or "us-east-1"
        self.prefix = prefix.strip("/")
        self._access = _secret("AWS_ACCESS_KEY_ID", "EVIDENCE_S3_ACCESS_KEY_FILE", env)
        self._secret_key = _secret("AWS_SECRET_ACCESS_KEY", "EVIDENCE_S3_SECRET_KEY_FILE", env)
        if not (self._access and self._secret_key):
            raise ValueError("the S3 credentials are needed (AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, or "
                             "EVIDENCE_S3_ACCESS_KEY_FILE and EVIDENCE_S3_SECRET_KEY_FILE)")
        self._http = http or request
        self._clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self.staging = staging or tempfile.mkdtemp(prefix="onedoorai-evidence-")

    # ---- requests -----------------------------------------------------------------------------------------------------
    def _url(self, key="", query=""):
        path = f"/{_quote(self.bucket, safe='-_.~')}" + (f"/{_quote(key, safe='-_.~/')}" if key else "")
        return self.endpoint + path + (f"?{query}" if query else "")

    def _call(self, method, key="", query="", body=None, extra=None):
        url = self._url(key, query)
        payload = body if body is not None else b""
        digest = hashlib.sha256(payload).hexdigest() if payload else EMPTY
        headers = {"host": urllib.parse.urlsplit(url).netloc, "x-amz-date": self._clock().strftime("%Y%m%dT%H%M%SZ"),
                   "x-amz-content-sha256": digest, **(extra or {})}
        headers["Authorization"] = authorization(method, url, headers, digest, self._access, self._secret_key, self.region)
        return self._http(method, url, body if method == "PUT" else None, headers)

    # ---- names --------------------------------------------------------------------------------------------------------
    def _key(self, alias, run_id, file=""):
        for part, what in ((alias, "alias"), (run_id, "run id")):
            if not part or "/" in part or part in (".", ".."):
                raise ValueError(f"{what} '{part}' is not a plain name")
        return f"{self.prefix}/{alias}/{run_id}/{file}"

    def uri(self, alias, run_id, file=""):
        return f"s3://{self.bucket}/{self._key(alias, run_id, file)}"

    # ---- the interface ------------------------------------------------------------------------------------------------
    def log_dir(self, alias, run_id):
        self._key(alias, run_id)
        path = os.path.join(self.staging, alias, run_id)
        os.makedirs(path, exist_ok=True)
        return path

    def put(self, alias, run_id, files):
        for file, data in files.items():
            key = self._key(alias, run_id, file)
            data = data if isinstance(data, bytes) else str(data).encode()
            kind = "application/json" if file.endswith(".json") else "application/octet-stream"
            try:
                self._call("PUT", key, body=data, extra={"If-None-Match": "*", "Content-Type": kind})
            except HttpError as e:
                if e.code == 412:
                    raise EvidenceExists(f"{self.uri(alias, run_id, file)} is already stored; evidence is never replaced") from None
                if e.code == 409:  # another write of the same name is in progress: this one is not stored
                    raise AdapterError(f"{self.uri(alias, run_id, file)} is being written by another run (409); "
                                       "evidence is never replaced") from None
                raise
        return EvidenceRef(alias=alias, run_id=run_id, uri=self.uri(alias, run_id))

    def _keys(self, prefix):
        token = None
        while True:
            q = {"list-type": "2", "prefix": prefix}
            if token:
                q["continuation-token"] = token
            body = self._call("GET", query=urllib.parse.urlencode(sorted(q.items()), quote_via=urllib.parse.quote))[1]
            root = ET.fromstring(body)
            ns = root.tag[:root.tag.index("}") + 1] if root.tag.startswith("{") else ""
            for c in root.findall(f"{ns}Contents"):
                yield c.findtext(f"{ns}Key") or ""
            if (root.findtext(f"{ns}IsTruncated") or "").lower() != "true":
                return
            token = root.findtext(f"{ns}NextContinuationToken")
            if not token:
                return

    def list(self, alias=None):
        prefix = f"{self.prefix}/{alias}/" if alias else f"{self.prefix}/"
        seen = set()
        for key in self._keys(prefix):
            parts = key[len(self.prefix) + 1:].split("/")
            if len(parts) >= 3 and parts[2] and (parts[0], parts[1]) not in seen:
                seen.add((parts[0], parts[1]))
                yield EvidenceRef(alias=parts[0], run_id=parts[1], uri=self.uri(parts[0], parts[1]))

    def write_once_check(self):
        """Whether this store refuses a second conditional PUT of one name (docs/EVIDENCE-S3.md): writes a small probe
        object twice under <prefix>/.write-once-check/. True: the second was refused (412). False: the store replaced
        it, so it must not hold evidence. The probe stays (a locked bucket keeps it until its retention ends)."""
        import secrets

        key = f"{self.prefix}/.write-once-check/{secrets.token_hex(8)}.json"
        self._call("PUT", key, body=b"{}", extra={"If-None-Match": "*", "Content-Type": "application/json"})
        try:
            self._call("PUT", key, body=b"{}", extra={"If-None-Match": "*", "Content-Type": "application/json"})
        except HttpError as e:
            if e.code in (412, 409):
                return True
            raise
        return False

    def get(self, uri):
        bucket, _, key = uri.removeprefix("s3://").partition("/")
        if bucket != self.bucket or not uri.startswith("s3://"):
            raise ValueError(f"{uri} is not in this store's bucket")
        if not key.startswith(self.prefix + "/") or "/../" in f"/{key}/":
            raise ValueError(f"{uri} is not in this store's evidence")
        return self._call("GET", key)[1]


def main(argv=None):
    """python -m onedoorai.adapters.evidence_store.s3 check: is the configured store write-once? (exit 0 yes, 1 no)"""
    import json
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if argv != ["check"]:
        print("usage: python -m onedoorai.adapters.evidence_store.s3 check", file=sys.stderr)
        return 2
    ok = S3().write_once_check()
    print(json.dumps({"message": "s3 write-once check", "write_once": ok,
                      "why": "a second conditional PUT was refused" if ok else
                      "the store replaced an object it was told not to: it must not hold evidence"}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
