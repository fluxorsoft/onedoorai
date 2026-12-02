"""Calls to Google's REST APIs with the identity of where the code runs (the metadata server), standard library only.

Every adapter takes `http` (a function like request() below) and `token` (a function returning an access token), so the
conformance tests run them against pretend services; nothing here reads a key file or a laptop's credentials.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request


class HttpError(Exception):
    def __init__(self, code, body=b""):
        super().__init__(f"HTTP {code}")
        self.code, self.body = code, body


def metadata_host():
    return os.environ.get("GCE_METADATA_HOST") or "metadata.google.internal"


_TOKEN = {"value": None, "until": 0.0}
_TOKEN_LOCK = threading.Lock()


def token():
    """An access token for the service account of the Cloud Run service or job this runs in. Kept until five minutes
    before it expires (live test 1.1.5: one metadata call per read made 64 parallel evidence reads slower than 16)."""
    with _TOKEN_LOCK:
        if _TOKEN["value"] and time.monotonic() < _TOKEN["until"]:
            return _TOKEN["value"]
        r = urllib.request.Request(f"http://{metadata_host()}/computeMetadata/v1/instance/service-accounts/default/token",
                                   headers={"Metadata-Flavor": "Google"})
        answer = json.load(urllib.request.urlopen(r, timeout=10))
        _TOKEN["value"] = answer["access_token"]
        _TOKEN["until"] = time.monotonic() + max(0, int(answer.get("expires_in") or 0) - 300)
        return _TOKEN["value"]


def request(method, url, body=None, headers=None, timeout=60):
    """(status, bytes). Raises HttpError for a status of 400 or more."""
    data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
    h = dict(headers or {})
    if data is not None and "Content-Type" not in h:
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as a:
            return a.status, a.read()
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read()) from None


def authed(http, token_fn):
    """http with the bearer token added."""
    def call(method, url, body=None, headers=None, **kw):
        return http(method, url, body, {**(headers or {}), "Authorization": "Bearer " + token_fn()}, **kw)
    return call
