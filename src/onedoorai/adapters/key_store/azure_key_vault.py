"""Azure Key Vault: the key store of the Azure edition. Standard library only (adapters/_azure.py: the runner's managed
identity; no key file, no person's login).

  <prefix>--<where>--<secret>        one Key Vault secret per key; each new value is a new version

  where    the team file's `project` (on Azure: the team's place name, usually the team's name)
  secret   llm-gateway-key, llm-key-<handle>, llm-eval-key-<role>, or the agents' map

Key Vault names allow letters, digits and dashes only (at most 127). A part with any other character (`.`, `_`) has each
such character turned into a dash and `-x<first 8 hex of its SHA-256>` added, so two parts never meet on one name;
clouds/azure's team module names the secrets it makes the same way (kv_name in clouds/azure/team).

- write() adds a version (PUT .../secrets/<name>), tagged onedoorai=key; Key Vault makes the secret on its first value.
- read() gives the newest version's value, or None when there is none or the newest version is disabled.
- retire() disables each version whose value is a deleted key (LiteLLM keeps a key as its SHA-256, so `gone` is those
  hashes): a disabled version cannot be read by anyone, apps included, until a person enables it again. When the newest
  version is disabled and nothing replaced it, read() gives None, as on the other editions.
- Key Vault encrypts every secret with keys it holds in its own HSMs; it has no customer-managed key for secrets (that is
  Managed HSM, a different product). The Azure edition's "your own keys" (kms_keys) covers storage and the database.

Settings: `vault` (KEY_STORE_VAULT: the vault's name, or its URL https://<name>.vault.azure.net), `prefix`
(KEY_STORE_PREFIX, default onedoorai).
"""
import hashlib
import os
import re
import urllib.parse

from .._azure import VAULT, AzureError, TokenSource, call, endpoint

API = "7.4"
_PLAIN = re.compile(r"^[A-Za-z0-9-]+$")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")


def _part(value, what):
    if not isinstance(value, str) or not _NAME.match(value) or value in (".", ".."):
        raise ValueError(f"{what} '{value}' is not a plain name")
    return value


def kv_name(part):
    """A name part as Key Vault allows it: unchanged when it is letters, digits and dashes; else each other character
    becomes a dash and -x<8 hex of its SHA-256> is added."""
    if _PLAIN.match(part):
        return part
    return re.sub(r"[^A-Za-z0-9-]", "-", part) + "-x" + hashlib.sha256(part.encode()).hexdigest()[:8]


class AzureKeyVault:
    name = "azure-key-vault"
    cloud = "azure"  # the cloud it belongs to (shown by the dashboard)

    def __init__(self, vault=None, prefix=None, tokens=None, http=None, environ=None):
        env = os.environ if environ is None else environ
        vault = vault or env.get("KEY_STORE_VAULT")
        if not vault:
            raise ValueError("the Key Vault is needed (vault, or KEY_STORE_VAULT)")
        self.url = endpoint("vault", vault if vault.startswith("https://") else f"https://{vault}.vault.azure.net", env)
        self.prefix = (prefix or env.get("KEY_STORE_PREFIX") or "onedoorai").strip("-")
        _part(self.prefix, "prefix")
        self._tokens = tokens or TokenSource(environ=env, http=http)
        self._http = http

    def secret_name(self, where, secret):
        n = f"{kv_name(self.prefix)}--{kv_name(_part(where, 'place'))}--{kv_name(_part(secret, 'secret'))}"
        if len(n) > 127:
            raise ValueError(f"the Key Vault name for {where}/{secret} is longer than 127 characters")
        return n

    def _call(self, method, path, body=None):
        url = f"{self.url}/secrets/{path}{'&' if '?' in path else '?'}api-version={API}"
        return call(method, url, resource=VAULT, tokens=self._tokens, body=body, http=self._http)[1]

    def write(self, where, value, secret="llm-gateway-key"):
        got = self._call("PUT", self.secret_name(where, secret), {"value": value, "tags": {"onedoorai": "key"}})
        return got["id"].rstrip("/").rsplit("/", 1)[-1]

    def read(self, where, secret):
        try:
            got = self._call("GET", self.secret_name(where, secret))
        except AzureError as e:
            if e.status == 404 or "SecretDisabled" in (e.code or "") or (e.status == 403 and "disabled" in e.message.lower()):
                return None
            raise
        if not (got.get("attributes") or {}).get("enabled", True):
            return None
        return got.get("value")

    def _versions(self, name):
        url = f"{self.url}/secrets/{name}/versions?api-version={API}&maxresults=25"
        while url:
            page = call("GET", url, resource=VAULT, tokens=self._tokens, http=self._http)[1]
            yield from page.get("value") or []
            url = page.get("nextLink")

    def retire(self, where, secret, gone):
        name = self.secret_name(where, secret)
        gone = set(gone or ())
        retired = []
        try:
            versions = list(self._versions(name))
        except AzureError as e:
            if e.status == 404:
                return []
            raise
        for v in versions:
            if not (v.get("attributes") or {}).get("enabled", True):
                continue
            vid = v["id"].rstrip("/").rsplit("/", 1)[-1]
            value = self._call("GET", f"{name}/{urllib.parse.quote(vid)}").get("value") or ""
            if hashlib.sha256(value.encode()).hexdigest() not in gone:
                continue
            self._call("PATCH", f"{name}/{urllib.parse.quote(vid)}", {"attributes": {"enabled": False}})
            retired.append(vid)
        return retired
