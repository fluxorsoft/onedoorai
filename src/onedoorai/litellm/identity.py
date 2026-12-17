"""Agents sign in with their own identity, not a copied key.

An agent sends `Authorization: Bearer <identity token>`. Two kinds are accepted (docs/IDENTITY.md):

- a Google ID token for its own service account, with the gateway's address as audience (Google Cloud edition, as in
  1.1.3 to 1.1.5): verified (Google's signature, issuer, audience, expiry), and the agent found by its service account;
- since 1.1.6, a token from an OIDC issuer the catalogue allow-lists (AGENT_ISSUERS): verified by the oidc identity
  adapter with the issuer's door audience, and the agent found by (issuer, subject) only. No email matching, no claim
  inference, and never a fall back to a person.

The filter chooses by the token's (unverified) issuer: a listed OIDC issuer goes to the oidc adapter; every other token
goes to the Google code path, unchanged. Either way the agent is found in the agents' map (written by the key step, read
through the key store: Secret Manager on Google Cloud, the same secret as 1.1.5; the files key store on a VM) and its own
key is passed on, so LiteLLM checks its budget, models and limits as for any key. LiteLLM's paid JWT sign-in is not used.

A stopped agent is refused here as soon as the map says so (30 s for OIDC agents; the Google map keeps 1.1.5's 300 s);
the kill switch for both is the key block (onedoorai agents stop), refused everywhere within LiteLLM's key cache (30 s).
"""
import json
import os
import threading
import time
import urllib.request

CERTS_URL = "https://www.googleapis.com/oauth2/v1/certs"
ISSUERS = {"accounts.google.com", "https://accounts.google.com"}
GOOGLE_MAP_SECONDS = 300
OIDC_MAP_SECONDS = 30


class Unavailable(ValueError):
    """An OIDC issuer's keys cannot be had: the filter answers 503 identity_unavailable (1.1.6, D4)."""


def looks_like_jwt(value):
    return value.count(".") == 2 and value.startswith("eyJ")


def signin_failed(kind, why, issuer=None):
    """agent.signin_failed: one log line per refused agent sign-in, never the token."""
    print(json.dumps({"severity": "WARNING", "message": "agent sign-in refused", "event": "agent.signin_failed",
                      "identity": kind, "issuer": issuer, "why": why}), flush=True)


class Identities:
    def __init__(self, audience, agents_secret, fetch=None, read_map=None, now=time.time, oidc=None):
        """audience: the Google audience (the gateway's address; None: no Google agents). agents_secret:
        "<where>/<secret>" of the agents' map. read_map: a function giving the map's text (default: the key store).
        oidc: an OidcIdentity for the allow-listed issuers, or None."""
        self.audience, self.agents_secret, self.now = audience, agents_secret, now
        self._fetch = fetch or (lambda: json.load(urllib.request.urlopen(CERTS_URL, timeout=10)))
        self._read_map = read_map or self._read_from_key_store
        self.oidc = oidc
        self._lock = threading.Lock()
        self._certs, self._certs_until = {}, 0.0
        self._map, self._map_read = {}, None  # the map and when it was last read (None: never)
        self._seen = {}  # Google token -> (claims, until): a token is verified once

    def certs(self):
        with self._lock:
            if self.now() > self._certs_until:
                self._certs, self._certs_until = self._fetch(), self.now() + 3600
            return self._certs

    def agents(self, max_age=GOOGLE_MAP_SECONDS):
        """The agents' map, read again when older than max_age. A failed read keeps the last good map (and never
        un-blocks a key: a stopped agent's key stays blocked in LiteLLM)."""
        with self._lock:
            if self._map_read is None or self.now() - self._map_read > max_age:
                try:
                    self._map = json.loads(self._read_map() or "{}")
                except Exception:  # keep the last good map; try again soon
                    pass
                self._map_read = self.now()
            return self._map

    # ---- Google (unchanged since 1.1.3) ----
    def verify(self, token):
        """The token's claims, or ValueError with the reason."""
        hit = self._seen.get(token)
        if hit and hit[1] > self.now():
            return hit[0]
        if not self.audience:  # no Google agents here; with OIDC issuers, the token's issuer is simply not one of them
            raise ValueError("the token's issuer is not an allowed issuer here" if self.oidc
                             else "Google identity tokens are not accepted here")
        from google.auth import jwt

        try:
            claims = jwt.decode(token, certs=self.certs(), audience=self.audience)
        except Exception as e:
            raise ValueError(f"the identity token is not valid ({type(e).__name__})") from None
        if claims.get("iss") not in ISSUERS or not claims.get("email") or claims.get("email_verified") is False:
            raise ValueError("the identity token is not a verified Google identity")
        if len(self._seen) > 2000:
            self._seen.clear()
        self._seen[token] = (claims, float(claims.get("exp", 0)))
        return claims

    def _google_key(self, token):
        try:
            email = self.verify(token)["email"]
        except ValueError as e:
            signin_failed("google", str(e))
            raise
        entry = self.agents().get(email)
        if not entry:
            signin_failed("google", "not an agent of any team")
            raise ValueError(f"{email} is not an agent of any team")
        return entry["key"], entry

    # ---- OIDC (1.1.6) ----
    def _oidc_key(self, token, issuer):
        from ..core.adapters import IdentityUnavailable, Unauthenticated

        try:
            p = self.oidc.verify(token, "door")
        except Unauthenticated as e:
            signin_failed("oidc", str(e), issuer)
            raise ValueError(str(e)) from None
        except IdentityUnavailable as e:  # no keys published or fetched yet: 503, never a pass
            signin_failed("oidc", str(e), issuer)
            raise Unavailable(str(e)) from None
        entry = self.agents(OIDC_MAP_SECONDS).get(f"oidc|{p.issuer}|{p.subject}")
        if not entry:
            signin_failed("oidc", "not an agent of any team", p.issuer)
            raise ValueError("this identity is not an agent of any team")
        if entry.get("stopped"):
            signin_failed("oidc", "the agent is stopped", p.issuer)
            raise ValueError("this agent is stopped")
        return entry["key"], entry

    def key_for(self, token):
        """The agent's key and who it is, for a valid token of a known agent; ValueError otherwise. Chosen by the
        token's issuer: an allow-listed OIDC issuer, else Google."""
        issuer = self.oidc.issuer_of(token) if self.oidc else None
        return self._oidc_key(token, issuer) if issuer else self._google_key(token)

    # ---- the map ----
    def _read_from_key_store(self):
        """The agents' map through the key store adapter (KEY_STORE: secret-manager by default, as 1.1.5; files on a
        VM). On Google Cloud this is the same secret, the same request and the same metadata-server token as 1.1.5."""
        where, secret = self.agents_secret.split("/", 1)
        return _read_secret(where, secret)


_identities = None


def _agent_issuers():
    """AGENT_ISSUERS (JSON), or the file AGENT_ISSUERS_FILE names (the open edition's generated door folder): the
    catalogue's identity_issuers that have a door audience. "" when none (a missing file is none)."""
    raw = os.environ.get("AGENT_ISSUERS")
    if not raw and os.environ.get("AGENT_ISSUERS_FILE"):
        try:
            with open(os.environ["AGENT_ISSUERS_FILE"], encoding="utf-8") as f:
                raw = f.read()
        except OSError:
            raw = ""
    return raw if raw and json.loads(raw) else ""


def published_jwks(prefix, read=None):
    """D4/D12: the issuer's keys as `onedoorai jwks` published them (<project>/<prefix><issuer name>, through the key
    store adapter), for a gateway with no internet route. The gateway never fetches from the issuer."""
    where, _, start = prefix.partition("/")

    def source(settings):
        raw = (read or _read_secret)(where, start + settings["name"])
        if not raw:
            raise LookupError("nothing published yet")
        return json.loads(raw)
    return source


def _read_secret(where, secret):
    """One secret through the key store named by KEY_STORE: secret-manager (the default, as 1.1.5), files (a VM), or any
    other installed key store (aws-secrets-manager on AWS), loaded by name."""
    name = os.environ.get("KEY_STORE") or "secret-manager"
    if name == "files":
        from ..adapters.key_store.files import Files

        return Files(root=os.environ.get("KEY_STORE_DIR")).read(where, secret)
    if name == "secret-manager":
        from ..adapters.key_store.secret_manager import SecretManager

        return SecretManager().read(where, secret)
    from ..core.adapters import load

    return load("key_store", name).read(where, secret)


def _oidc_from_environment():
    """The oidc adapter for the agents' issuers, or None. With AGENT_JWKS_PREFIX (<project>/<name>-jwks-, the Google
    edition) the keys are the published ones, re-read every 5 minutes; otherwise fetched from the issuer."""
    raw = _agent_issuers()
    if not raw:
        return None
    from ..adapters.identity.oidc import OidcIdentity

    prefix = os.environ.get("AGENT_JWKS_PREFIX")
    if prefix:
        return OidcIdentity(json.loads(raw), jwks_source=published_jwks(prefix), refresh=300)
    return OidcIdentity(json.loads(raw))


def identities():
    """The gateway's one Identities, when agents are on: AGENTS_SECRET and GATEWAY_AUDIENCE (Google agents) or agent
    issuers (OIDC agents) set; else None."""
    global _identities
    if _identities is None and os.environ.get("AGENTS_SECRET") and (os.environ.get("GATEWAY_AUDIENCE") or _agent_issuers()):
        _identities = Identities(os.environ.get("GATEWAY_AUDIENCE"), os.environ["AGENTS_SECRET"],
                                 oidc=_oidc_from_environment())
    return _identities
