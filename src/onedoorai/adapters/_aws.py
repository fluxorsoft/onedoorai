"""AWS for the adapters, standard library only: Signature Version 4, the credentials a container has, and the two request
styles the AWS edition's adapters use (JSON 1.1 for Secrets Manager, REST JSON for Bedrock). Like the S3 evidence store,
which these helpers came from (its request signing is tested on AWS's published examples, tests/test_s3.py).

Credentials, in this order (the first found is used):
  1. AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY (and AWS_SESSION_TOKEN) from the environment;
  2. the ECS task role: AWS_CONTAINER_CREDENTIALS_RELATIVE_URI (the agent at 169.254.170.2), or
     AWS_CONTAINER_CREDENTIALS_FULL_URI with AWS_CONTAINER_AUTHORIZATION_TOKEN (or _FILE). Refreshed before they expire.
Nothing is read from ~/.aws: a service runs as its own role, never as a person's profile.

Addresses are the regional public names (secretsmanager.<region>.amazonaws.com, bedrock-runtime.<region>.amazonaws.com);
inside the AWS edition's VPC, interface endpoints with private DNS make the same names resolve to private addresses, so
nothing here knows whether a call leaves the network.
"""
import datetime
import hashlib
import hmac
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request

from ..core.adapters import AdapterError

EMPTY = hashlib.sha256(b"").hexdigest()
ECS_AGENT = "http://169.254.170.2"


# ---- AWS Signature Version 4 ---------------------------------------------------------------------------------------------
def _quote(value, safe="-_.~"):
    return urllib.parse.quote(value, safe=safe)


def canonical_query(query):
    """The query string as SigV4 signs it: each name and value encoded, sorted by name then value."""
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    return "&".join(f"{_quote(k)}={_quote(v)}" for k, v in sorted(pairs))


def canonical_request(method, path, query, headers, payload_hash, service="s3"):
    """(canonical request, signed header names). S3 paths are encoded once (no double encoding); other services encode
    each segment of the path again, as SigV4 asks."""
    names = sorted(h.lower() for h in headers)
    values = {h.lower(): " ".join(str(v).strip().split()) for h, v in headers.items()}
    if service == "s3":
        canon_path = _quote(urllib.parse.unquote(path) or "/", safe="-_.~/")
    else:
        canon_path = _quote(path or "/", safe="-_.~/")
    canon = "\n".join([method, canon_path, canonical_query(query),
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
    canon, signed = canonical_request(method, u.path, u.query, headers, payload_hash, service)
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


# ---- credentials --------------------------------------------------------------------------------------------------------
class Credentials:
    def __init__(self, access_key, secret_key, token=None, expires=None):
        self.access_key, self.secret_key, self.token, self.expires = access_key, secret_key, token, expires

    def __repr__(self):  # never the values
        return f"Credentials(access_key='{(self.access_key or '')[:4]}...', expires={self.expires})"


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


def _parse_time(value):
    if not value:
        return None
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))


class CredentialSource:
    """The credentials to sign with, from the environment or the ECS task role; role credentials are fetched again five
    minutes before they expire. One per adapter; safe across threads."""

    def __init__(self, environ=None, http=None, clock=None):
        self.env = os.environ if environ is None else environ
        self._http = http or request
        self._clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self._lock = threading.Lock()
        self._cached = None

    def _from_environment(self):
        key, secret = self.env.get("AWS_ACCESS_KEY_ID"), self.env.get("AWS_SECRET_ACCESS_KEY")
        if key and secret:
            return Credentials(key, secret, self.env.get("AWS_SESSION_TOKEN") or None)
        return None

    def _from_container(self):
        relative, full = self.env.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI"), self.env.get("AWS_CONTAINER_CREDENTIALS_FULL_URI")
        if not (relative or full):
            return None
        url = ECS_AGENT + relative if relative else full
        headers = {}
        token = self.env.get("AWS_CONTAINER_AUTHORIZATION_TOKEN")
        if self.env.get("AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE"):
            token = _read(self.env["AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE"])
        if token and not relative:
            headers["Authorization"] = token
        try:
            body = json.loads(self._http("GET", url, None, headers)[1])
        except Exception as e:
            raise AdapterError(f"the task role's credentials could not be had ({type(e).__name__})") from None
        return Credentials(body["AccessKeyId"], body["SecretAccessKey"], body.get("Token"), _parse_time(body.get("Expiration")))

    def get(self):
        static = self._from_environment()
        if static:
            return static
        with self._lock:
            now = self._clock()
            c = self._cached
            if c is None or (c.expires and c.expires - now < datetime.timedelta(minutes=5)):
                c = self._from_container()
                if c is None:
                    raise AdapterError("no AWS credentials: set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, or run as an "
                                       "ECS task with a task role")
                self._cached = c
            return c


# ---- signed calls -------------------------------------------------------------------------------------------------------
class AwsError(AdapterError):
    """An AWS API refused a call: the HTTP status, AWS's error type (ResourceNotFoundException, ...) and its message."""

    def __init__(self, status, kind, message=""):
        super().__init__(f"{kind or 'error'} (HTTP {status}){': ' + message if message else ''}")
        self.status, self.kind, self.message = status, kind, message


def _error(e):
    kind, message = "", ""
    try:
        body = json.loads(e.body or b"{}")
        kind = (body.get("__type") or body.get("code") or "").rsplit("#", 1)[-1]
        message = body.get("message") or body.get("Message") or ""
    except Exception:
        pass
    return AwsError(e.code, kind, message)


def signed(method, url, *, service, region, credentials, body=b"", headers=None, http=None, clock=None):
    """One signed call: (status, bytes). The payload hash is signed (x-amz-content-sha256), and the session token when
    the credentials have one."""
    http = http or request
    clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))
    c = credentials.get() if hasattr(credentials, "get") else credentials
    payload = body or b""
    digest = hashlib.sha256(payload).hexdigest() if payload else EMPTY
    h = {"host": urllib.parse.urlsplit(url).netloc, "x-amz-date": clock().strftime("%Y%m%dT%H%M%SZ"),
         "x-amz-content-sha256": digest, **(headers or {})}
    if c.token:
        h["x-amz-security-token"] = c.token
    h["Authorization"] = authorization(method, url, h, digest, c.access_key, c.secret_key, region, service)
    return http(method, url, payload if method in ("PUT", "POST") else None, h)


def endpoint(service, region, environ=None):
    """https://<service>.<region>.amazonaws.com, or ONEDOORAI_AWS_ENDPOINT_<SERVICE> (tests, a local stand-in)."""
    env = os.environ if environ is None else environ
    override = env.get("ONEDOORAI_AWS_ENDPOINT_" + service.upper().replace("-", "_"))
    return (override or f"https://{service}.{region}.amazonaws.com").rstrip("/")


def json_call(service, target, payload, *, region, credentials, signing_name=None, http=None, clock=None, environ=None):
    """An AWS JSON 1.1 call (Secrets Manager and others): POST / with X-Amz-Target. Returns the parsed answer; raises
    AwsError with AWS's error type."""
    url = endpoint(service, region, environ) + "/"
    try:
        _, body = signed("POST", url, service=signing_name or service, region=region, credentials=credentials,
                         body=json.dumps(payload).encode(), http=http, clock=clock,
                         headers={"content-type": "application/x-amz-json-1.1", "x-amz-target": target})
    except HttpError as e:
        raise _error(e) from None
    return json.loads(body or b"{}")


def rest_json(method, service, path, payload=None, *, region, credentials, signing_name=None, http=None, clock=None,
              environ=None):
    """An AWS REST JSON call (Bedrock and others): METHOD <endpoint><path> with a JSON body. Returns the parsed answer;
    raises AwsError."""
    url = endpoint(service, region, environ) + path
    body = json.dumps(payload).encode() if payload is not None else b""
    try:
        _, answer = signed(method, url, service=signing_name or service, region=region, credentials=credentials,
                           body=body, http=http, clock=clock,
                           headers={"content-type": "application/json", "accept": "application/json"})
    except HttpError as e:
        raise _error(e) from None
    return json.loads(answer or b"{}")
