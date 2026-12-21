"""Azure for the adapters, standard library only: Microsoft Entra ID tokens for the identity a container runs as, and JSON
calls to Azure's data-plane APIs (Key Vault, Blob Storage, Content Safety, Language). Like adapters/_aws.py for AWS.

Tokens, in this order (the first that applies is used):
  1. a service principal: AZURE_TENANT_ID, AZURE_CLIENT_ID and AZURE_CLIENT_SECRET (a build machine, a laptop test);
  2. a federated token: AZURE_TENANT_ID, AZURE_CLIENT_ID and AZURE_FEDERATED_TOKEN_FILE (workload identity);
  3. the managed identity of a Container App or Job: IDENTITY_ENDPOINT and IDENTITY_HEADER, with AZURE_CLIENT_ID naming the
     user-assigned identity to use (the Azure edition gives every app its own);
  4. the instance metadata service (a VM's managed identity), with AZURE_CLIENT_ID when set.
Nothing is read from ~/.azure: a service runs as its own identity, never as a person's login. A token is cached per
resource and fetched again five minutes before it expires.

Addresses are the services' public names (<vault>.vault.azure.net, <account>.blob.core.windows.net,
<resource>.cognitiveservices.azure.com); inside the Azure edition's network, private endpoints and private DNS zones make
the same names resolve to private addresses, so nothing here knows whether a call leaves the network.
"""
import datetime
import json
import os
import threading
import urllib.parse

from ..core.adapters import AdapterError
from ._aws import HttpError, request

AUTHORITY = "https://login.microsoftonline.com"
IMDS = "http://169.254.169.254/metadata/identity/oauth2/token"
# the resources (token audiences) the adapters ask for
VAULT = "https://vault.azure.net"
STORAGE = "https://storage.azure.com"
COGNITIVE = "https://cognitiveservices.azure.com"
MANAGEMENT = "https://management.azure.com"


class AzureError(AdapterError):
    """An Azure API refused a call: the HTTP status, Azure's error code (SecretNotFound, BlobAlreadyExists, ...) and its
    message."""

    def __init__(self, status, code, message=""):
        super().__init__(f"{code or 'error'} (HTTP {status}){': ' + message if message else ''}")
        self.status, self.code, self.message = status, code, message


def error_of(e):
    """An AzureError from an HttpError: JSON ({"error": {"code", "message"}}) or Storage's XML (<Code>...</Code>)."""
    code, message = "", ""
    body = e.body or b""
    try:
        d = json.loads(body or b"{}")
        err = d.get("error") if isinstance(d.get("error"), dict) else d
        code = err.get("code") or err.get("Code") or ""
        message = err.get("message") or err.get("Message") or ""
        inner = err.get("innererror") or {}
        if isinstance(inner, dict) and inner.get("code"):
            code = f"{code}.{inner['code']}" if code else inner["code"]
    except Exception:
        text = body.decode("utf-8", "replace")
        if "<Code>" in text:
            code = text.split("<Code>", 1)[1].split("</Code>", 1)[0]
        if "<Message>" in text:
            message = text.split("<Message>", 1)[1].split("</Message>", 1)[0].splitlines()[0]
    return AzureError(e.code, code, message)


class Token:
    def __init__(self, value, expires):
        self.value, self.expires = value, expires

    def __repr__(self):  # never the value
        return f"Token(expires={self.expires})"


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _expiry(body, clock):
    """When a token answer says it expires: expires_on (seconds since 1970, or a date) or expires_in (seconds)."""
    on = body.get("expires_on")
    if on:
        try:
            return datetime.datetime.fromtimestamp(int(float(on)), datetime.timezone.utc)
        except ValueError:
            try:
                return datetime.datetime.fromisoformat(str(on).replace("Z", "+00:00"))
            except ValueError:
                pass
    return clock() + datetime.timedelta(seconds=int(body.get("expires_in") or 3600))


class TokenSource:
    """Entra ID access tokens for one identity, per resource (VAULT, STORAGE, COGNITIVE); see the module's notes for the
    order. One per adapter; safe across threads."""

    def __init__(self, environ=None, http=None, clock=None):
        self.env = os.environ if environ is None else environ
        self._http = http or request
        self._clock = clock or _now
        self._lock = threading.Lock()
        self._cache = {}

    def how(self):
        """Which way tokens are had here: secret, federated, container, vm (no value read)."""
        e = self.env
        if e.get("AZURE_TENANT_ID") and e.get("AZURE_CLIENT_ID") and e.get("AZURE_CLIENT_SECRET"):
            return "secret"
        if e.get("AZURE_TENANT_ID") and e.get("AZURE_CLIENT_ID") and e.get("AZURE_FEDERATED_TOKEN_FILE"):
            return "federated"
        if e.get("IDENTITY_ENDPOINT") and e.get("IDENTITY_HEADER"):
            return "container"
        return "vm"

    def _client_credentials(self, resource, assertion=None):
        e = self.env
        form = {"grant_type": "client_credentials", "client_id": e["AZURE_CLIENT_ID"], "scope": resource + "/.default"}
        if assertion is None:
            form["client_secret"] = e["AZURE_CLIENT_SECRET"]
        else:
            form["client_assertion_type"] = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
            form["client_assertion"] = assertion
        authority = (e.get("AZURE_AUTHORITY_HOST") or AUTHORITY).rstrip("/")
        url = f"{authority}/{e['AZURE_TENANT_ID']}/oauth2/v2.0/token"
        _, body = self._http("POST", url, urllib.parse.urlencode(form).encode(),
                             {"content-type": "application/x-www-form-urlencoded"})
        return json.loads(body)

    def _fetch(self, resource):
        how, e = self.how(), self.env
        try:
            if how == "secret":
                body = self._client_credentials(resource)
            elif how == "federated":
                with open(e["AZURE_FEDERATED_TOKEN_FILE"], encoding="utf-8") as f:
                    body = self._client_credentials(resource, f.read().strip())
            elif how == "container":
                q = {"resource": resource, "api-version": "2019-08-01"}
                if e.get("AZURE_CLIENT_ID"):
                    q["client_id"] = e["AZURE_CLIENT_ID"]
                url = e["IDENTITY_ENDPOINT"] + "?" + urllib.parse.urlencode(q)
                body = json.loads(self._http("GET", url, None, {"X-IDENTITY-HEADER": e["IDENTITY_HEADER"]})[1])
            else:
                q = {"resource": resource, "api-version": "2018-02-01"}
                if e.get("AZURE_CLIENT_ID"):
                    q["client_id"] = e["AZURE_CLIENT_ID"]
                body = json.loads(self._http("GET", IMDS + "?" + urllib.parse.urlencode(q), None, {"Metadata": "true"})[1])
        except HttpError as x:
            raise AdapterError(f"no Azure token ({how}): {error_of(x)}") from None
        except (OSError, KeyError, ValueError) as x:
            raise AdapterError(f"no Azure token ({how}): {type(x).__name__}") from None
        if not body.get("access_token"):
            raise AdapterError(f"no Azure token ({how}): the answer had none")
        return Token(body["access_token"], _expiry(body, self._clock))

    def get(self, resource):
        """A valid access token (its value) for the resource."""
        with self._lock:
            t = self._cache.get(resource)
            if t is None or t.expires - self._clock() < datetime.timedelta(minutes=5):
                t = self._fetch(resource)
                self._cache[resource] = t
            return t.value


def endpoint(name, default, environ=None):
    """The default address, or ONEDOORAI_AZURE_ENDPOINT_<NAME> (tests, a local stand-in)."""
    env = os.environ if environ is None else environ
    return (env.get("ONEDOORAI_AZURE_ENDPOINT_" + name.upper().replace("-", "_")) or default).rstrip("/")


def call(method, url, *, resource, tokens, body=None, headers=None, http=None, raw=False):
    """One call with a bearer token for the resource: (status, parsed JSON or bytes with raw=True, headers dict when the
    transport gives them). JSON bodies are sent as JSON; bytes as they are. Raises AzureError."""
    http = http or request
    h = {"authorization": "Bearer " + tokens.get(resource), "accept": "application/json", **(headers or {})}
    data = None
    if body is not None:
        if isinstance(body, (bytes, bytearray)):
            data = bytes(body)
        else:
            data = json.dumps(body).encode()
            h.setdefault("content-type", "application/json")
    try:
        status, answer = http(method, url, data, h)[:2]
    except HttpError as e:
        raise error_of(e) from None
    if raw:
        return status, answer
    return status, json.loads(answer) if answer else {}


# ---- a local token endpoint for Terraform ---------------------------------------------------------------------------------
def token_server(port=9001, environ=None, http=None):
    """An HTTP server on 127.0.0.1:<port> that answers a token request as the instance metadata service does (GET
    ?resource=...&api-version=...), with a token this identity has (TokenSource). For Terraform's azurerm state backend
    in a Container Apps job: Terraform 1.16 calls a managed identity in the VM way only (no X-IDENTITY-HEADER), and takes
    `msi_endpoint`, which is pointed here. Only the loopback address; no value is logged."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    tokens = TokenSource(environ=environ, http=http)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            resource = (q.get("resource") or [""])[0].rstrip("/")
            if not resource.startswith("https://"):
                self.send_error(400, "resource is needed")
                return
            try:
                value = tokens.get(resource)
                expires = tokens._cache[resource].expires
            except AdapterError as e:
                self.send_error(502, str(e))
                return
            left = max(int((expires - tokens._clock()).total_seconds()), 0)
            body = json.dumps({"access_token": value, "token_type": "Bearer", "resource": resource,
                               "expires_in": str(left), "expires_on": str(int(expires.timestamp()))}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):  # no request lines: the query names only a resource, but keep the log quiet
            pass

    class Server(ThreadingHTTPServer):
        def handle_error(self, request, client_address):  # a client that hung up early (Terraform's provider, live
            pass  # test 2026-12-20): no traceback in the runner's log; the client asks again

    return Server(("127.0.0.1", port), Handler)


def main(argv=None):
    """python -m onedoorai.adapters._azure token-server [port]: the local token endpoint (see token_server)."""
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] != "token-server":
        print("usage: python -m onedoorai.adapters._azure token-server [port]", file=sys.stderr)
        return 2
    server = token_server(int(argv[1]) if len(argv) > 1 else 9001)
    print(json.dumps({"message": "azure token server", "port": server.server_address[1], "how": TokenSource().how()}),
          flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
