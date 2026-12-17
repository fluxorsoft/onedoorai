"""onedoorai jwks (1.1.6, D12): publish allow-listed issuers' signing keys where the Google gateway can read them.

The gateway's network has no internet route, so it cannot fetch a hosted identity provider's JWKS. This step runs as its
own Cloud Run job (the runner's image and service account, MODE=jwks, Cloud Run's default egress, no VPC), hourly:

  for each allow-listed issuer: fetch its JWKS (https only, no redirect to another host), check it, merge it with the
  previous published set, and add ONE new version of the secret <prefix><issuer name> when the set changed.

- Only the issuers in JWKS_ISSUERS (the platform's agent_issuers, resolved from the settings at plan time) are fetched.
- Checked before publishing: JSON with a non-empty `keys` list, at most 64 KB; each key kty RSA or EC, a kid, and no
  private part; each signing key (use absent or "sig") alg absent or one the issuer allows and its public parts. Keys
  with use "enc" are left out (never published; counted in the log line). Anything else, or no signing key: nothing is
  published and the run fails (the gateway keeps verifying with the last published set).
- Rotation: a key the issuer stops serving stays published for 7 days after it was last seen (`retired_at`), so tokens
  signed by the old and the new key both verify during a transition.
- A refresh with no change publishes nothing. Versions beyond the newest 10 are destroyed.
- One log line per issuer: message "jwks", issuer, result (published | unchanged | failed), keys, fetched_at.

Environment: JWKS_ISSUERS (JSON: the catalogue's identity_issuers entries to publish), JWKS_PROJECT, JWKS_PREFIX
(<name>-jwks-). The gateway side reads the same secret through AGENT_JWKS_PREFIX (onedoorai.litellm.identity).
"""
import base64
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

MAX_BYTES = 64 * 1024
GRACE = datetime.timedelta(days=7)
KEEP_VERSIONS = 10
PRIVATE = ("d", "p", "q", "dp", "dq", "qi", "oth", "k")
PUBLIC = {"RSA": ("n", "e"), "EC": ("crv", "x", "y")}


class Refused(Exception):
    """The issuer's answer is not published (the reason is logged; nothing changes at the gateway)."""


class _SameHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlparse(req.full_url), urllib.parse.urlparse(newurl)
        if new.scheme != "https" or new.hostname != old.hostname:
            raise Refused(f"a redirect to another host or scheme is refused ({new.scheme}://{new.hostname})")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def https_get(url):
    """bytes, at most MAX_BYTES + 1 read. https only; redirects only within the same host."""
    if not str(url).startswith("https://"):
        raise Refused(f"{url}: only https:// is fetched")
    opener = urllib.request.build_opener(_SameHost)
    with opener.open(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=20) as r:
        return r.read(MAX_BYTES + 1)


def check(raw, algorithms=None, skipped=None):
    """The JWKS's signing keys, checked; Refused otherwise. Keys with use "enc" (Keycloak serves an RSA-OAEP key beside
    its signing key by default) are left out, never published, and their kids added to `skipped`; they are still checked
    for private parts. A set with no signing key left is refused."""
    if len(raw) > MAX_BYTES:
        raise Refused("the JWKS is larger than 64 KB")
    try:
        doc = json.loads(raw)
    except ValueError:
        raise Refused("the JWKS is not JSON") from None
    keys = doc.get("keys") if isinstance(doc, dict) else None
    if not isinstance(keys, list) or not keys:
        raise Refused("the JWKS has no keys")
    seen = set()
    for k in keys:
        if not isinstance(k, dict):
            raise Refused("a key is not an object")
        kty = k.get("kty")
        if kty not in PUBLIC:
            raise Refused(f"key type {kty!r} is not RSA or EC")
        if not k.get("kid") or not isinstance(k["kid"], str):
            raise Refused("a key has no kid")
        if k["kid"] in seen:
            raise Refused(f"kid {k['kid']} appears twice")
        seen.add(k["kid"])
        if any(p in k for p in PRIVATE):  # any key, an encryption key included
            raise Refused(f"key {k['kid']} has a private part")
        if k.get("use") == "enc":  # an encryption key never verifies a token: left out, not published
            if skipped is not None:
                skipped.append(k["kid"])
            continue
        if k.get("use") not in (None, "sig"):
            raise Refused(f"key {k['kid']}: use {k.get('use')!r} is not sig")
        if k.get("alg") is not None and algorithms and k["alg"] not in algorithms:
            raise Refused(f"key {k['kid']}: alg {k['alg']} is not allowed for this issuer")
        if not all(isinstance(k.get(p), str) and k.get(p) for p in PUBLIC[kty]):
            raise Refused(f"key {k['kid']} lacks its public parts")
    signing = [k for k in keys if k.get("use") != "enc"]
    if not signing:
        raise Refused("the JWKS has no signing key (use sig or no use)")
    return signing


def discover(settings, get=https_get):
    if settings.get("jwks_uri"):
        return settings["jwks_uri"]
    try:
        doc = json.loads(get(settings["issuer"].rstrip("/") + "/.well-known/openid-configuration"))
    except ValueError:
        raise Refused("the discovery document is not JSON") from None
    if doc.get("issuer") != settings["issuer"]:
        raise Refused("the discovery document names another issuer")
    uri = doc.get("jwks_uri")
    if not isinstance(uri, str) or not uri.startswith("https://"):
        raise Refused("the discovery document has no https jwks_uri")
    return uri


def _iso(t):
    return t.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s):
    return datetime.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)


def merge(current, previous, now):
    """The set to publish: the issuer's current keys, plus each previously published key it no longer serves, kept for
    7 days from when it was first missing (retired_at). Returns the document's keys (retired ones carry retired_at)."""
    out = [dict(k) for k in current]
    have = {k["kid"] for k in current}
    for k in (previous or {}).get("keys", []):
        if k.get("kid") in have:
            continue
        retired = k.get("retired_at") or _iso(now)
        if now - _parse(retired) < GRACE:
            out.append({**k, "retired_at": retired})
    return out


def _same(a, b):
    def key(ks):
        return sorted(json.dumps(k, sort_keys=True) for k in ks)
    return key(a) == key(b)


def refresh(issuer, store, get=https_get, now=None):
    """One issuer: (result, document). result is published or unchanged; Refused when nothing is published."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    skipped = []
    current = check(get(discover(issuer, get)), issuer.get("algorithms"), skipped)
    previous = store.read(issuer["name"])
    previous = json.loads(previous) if previous else None
    keys = merge(current, previous, now)
    if previous and _same(keys, previous.get("keys", [])):
        return "unchanged", {**previous, "skipped": len(skipped)}
    doc = {"issuer": issuer["issuer"], "keys": keys, "fetched_at": _iso(now)}
    store.write(issuer["name"], json.dumps(doc, sort_keys=True))
    store.prune(issuer["name"], KEEP_VERSIONS)
    return "published", {**doc, "skipped": len(skipped)}


class SecretStore:
    """<prefix><issuer name> in one project's Secret Manager, as the job's own identity (the metadata server)."""

    def __init__(self, project, prefix, token=None):
        from .keys import _metadata_token

        self.project, self.prefix, self._token = project, prefix, token or _metadata_token

    def _call(self, url, body=None, method=None):
        r = urllib.request.Request(url, json.dumps(body).encode() if body is not None else None, method=method,
                                   headers={"Authorization": "Bearer " + self._token(), "Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=30) as a:
            return json.load(a)

    def _base(self, name):
        return f"https://secretmanager.googleapis.com/v1/projects/{self.project}/secrets/{self.prefix}{name}"

    def read(self, name):
        try:
            got = self._call(self._base(name) + "/versions/latest:access")
        except urllib.error.HTTPError as e:
            if e.code == 404:  # no version yet
                return None
            raise
        return base64.b64decode(got["payload"]["data"]).decode()

    def write(self, name, value):
        self._call(self._base(name) + ":addVersion", {"payload": {"data": base64.b64encode(value.encode()).decode()}})

    def prune(self, name, keep):
        versions, token = [], None
        while True:
            q = "?pageSize=100" + (f"&pageToken={token}" if token else "")
            page = self._call(self._base(name) + "/versions" + q)
            versions += [v for v in page.get("versions", []) if v.get("state") != "DESTROYED"]
            token = page.get("nextPageToken")
            if not token:
                break
        versions.sort(key=lambda v: int(v["name"].rsplit("/", 1)[-1]), reverse=True)
        for v in versions[keep:]:
            self._call(f"https://secretmanager.googleapis.com/v1/{v['name']}:destroy", {})


class KeyStoreJwks:
    """The AWS edition (and any other key store adapter): <issuer name> in the place JWKS_PREFIX names (jwks/: on AWS
    the secret <prefix>/jwks/<issuer>), through the key store adapter KEY_STORE. Old versions need no pruning there:
    Secrets Manager keeps the current and previous version labelled and drops unlabelled ones itself."""

    def __init__(self, store, where):
        self.store, self.where = store, where

    def read(self, name):
        return self.store.read(self.where, name)

    def write(self, name, value):
        self.store.write(self.where, value, name)

    def prune(self, name, keep):
        return None


def run(issuers, store, get=https_get, now=None, say=print):
    failed = 0
    for issuer in issuers:
        line = {"message": "jwks", "issuer": issuer.get("name")}
        try:
            result, doc = refresh(issuer, store, get, now)
            line.update(result=result, keys=len(doc["keys"]), fetched_at=doc.get("fetched_at"))
            if doc.get("skipped"):
                line["skipped_enc"] = doc["skipped"]  # encryption keys left out
        except (Refused, urllib.error.URLError, OSError, ValueError, KeyError) as e:
            failed += 1
            line.update(severity="ERROR", result="failed", why=str(e)[:300] or type(e).__name__)
        say(json.dumps(line), flush=True)
    return 1 if failed else 0


def main(argv=None):
    issuers = json.loads(os.environ.get("JWKS_ISSUERS") or "[]")
    if not issuers:
        raise SystemExit("JWKS_ISSUERS names no issuer")
    from .adapters.identity.oidc import issuers_from

    checked = issuers_from(issuers)  # the same checks as the gateway's (https issuer, algorithms)
    if os.environ.get("JWKS_PROJECT"):  # Google Cloud, as in 1.1.6
        store = SecretStore(os.environ["JWKS_PROJECT"], os.environ.get("JWKS_PREFIX", "llm-jwks-"))
    else:  # any other key store adapter (aws-secrets-manager on AWS): JWKS_PREFIX is the place, e.g. jwks/
        from .core.adapters import load

        store = KeyStoreJwks(load("key_store", os.environ["KEY_STORE"]), os.environ.get("JWKS_PREFIX", "jwks/").strip("/"))
    return run([{**v, "name": n} for n, v in checked.items()], store)


if __name__ == "__main__":
    sys.exit(main())
