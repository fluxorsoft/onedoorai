"""OIDC sign-in (1.1.6): tokens from the identity providers the catalogue allow-lists (`identity_issuers`), on any cloud.

The adapter verifies a token and gives its claims. It never decides whether the caller is an agent or a person: the agent
path looks the (issuer, subject) up in the agents' map, the key desk looks the caller up among team members, and neither
falls back into the other (docs/IDENTITY.md).

Checks, all required:
- `iss` exactly one allow-listed issuer (no trailing-slash or case folding);
- `alg` in the issuer's `algorithms` (default RS256 and ES256; `none` and every HS* refused when the adapter loads), and
  the signature verified against that issuer's trusted keys (its JWKS: fetched over HTTPS, or given by `jwks_source`, as
  the Google edition does from Secret Manager);
- `aud` contains the issuer's audience for the side asking: `door_audience` for the door, `keydesk_audience` for the key
  desk, so a token minted for one is refused by the other;
- `exp` and `iat` present, `exp - iat` at most one hour (plus the leeway; 90 minutes for an issuer with kind: entra,
  whose access tokens last 60 to 90 minutes by default), `exp` and `nbf` within the leeway (60 s);
- `sub` present.

An unknown key id makes one refetch of the issuer's keys; another within a minute does not (a stream of forged key ids
cannot make the door call the issuer). PyJWT and cryptography come with LiteLLM's proxy (the door and gateway images).
"""
import base64
import json
import threading
import time
import urllib.request

from ...core.adapters import IdentityUnavailable, Principal, SettingsError, Unauthenticated

MAX_LIFETIME = 3600
ENTRA_MAX_LIFETIME = 5400  # Entra ID's default access tokens live 60 to 90 minutes
DEFAULT_ALGORITHMS = ("RS256", "ES256")
ALLOWED_ALGORITHMS = {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"}
KINDS = ("generic", "entra")
SIDES = {"door": "door_audience", "keydesk": "keydesk_audience"}


def _https_json(url):
    if not url.startswith("https://"):
        raise Unauthenticated(f"{url}: keys and discovery are read over HTTPS only")
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.load(r)


def unverified(token, part):
    """A token's header (part 0) or claims (part 1), NOT verified: only to choose an issuer before verifying."""
    try:
        seg = (token or "").split(".")[part]
        return json.loads(base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4)))
    except Exception:
        raise Unauthenticated("the token is not a signed token") from None


def issuers_from(catalogue_issuers):
    """{name: settings} from the catalogue's `identity_issuers`, checked. SettingsError on a broken entry."""
    out = {}
    for i, e in enumerate(catalogue_issuers or []):
        name = e.get("name")
        where = f"identity_issuers[{i}] ({name or 'no name'})"
        if not name or not isinstance(name, str) or "|" in name:
            raise SettingsError(f"{where}: needs a name without '|'")
        if name in out:
            raise SettingsError(f"{where}: the name is used twice")
        if not str(e.get("issuer") or "").startswith("https://"):
            raise SettingsError(f"{where}: issuer must be the provider's exact https:// issuer")
        algs = tuple(e.get("algorithms") or DEFAULT_ALGORITHMS)
        bad = [a for a in algs if a not in ALLOWED_ALGORITHMS]
        if bad:
            raise SettingsError(f"{where}: algorithms {bad} are refused (none and HS* never; asymmetric only)")
        if e.get("door_audience") and e.get("door_audience") == e.get("keydesk_audience"):
            raise SettingsError(f"{where}: door_audience and keydesk_audience must differ")
        if not (e.get("door_audience") or e.get("keydesk_audience")):
            raise SettingsError(f"{where}: needs door_audience, keydesk_audience or both")
        if e.get("kind", "generic") not in KINDS:
            raise SettingsError(f"{where}: kind is one of {KINDS}")
        if e.get("jwks_uri") and not str(e["jwks_uri"]).startswith("https://"):
            raise SettingsError(f"{where}: jwks_uri must be https://")
        leeway = int(e.get("leeway", 60))
        if not 0 <= leeway <= 300:
            raise SettingsError(f"{where}: leeway is 0 to 300 seconds")
        out[name] = {**e, "algorithms": algs, "leeway": leeway, "kind": e.get("kind", "generic"),
                     "single_tenant": bool(e.get("single_tenant", False)),
                     "allowed_groups": tuple(e.get("allowed_groups") or ())}
    return out


class OidcIdentity:
    name = "oidc"
    cloud = None  # any cloud

    def __init__(self, issuers=(), *, fetch=None, jwks_source=None, now=time.time, refresh=3600):
        """issuers: the catalogue's `identity_issuers` (a list) or an already checked {name: settings}.
        fetch: url -> JSON (tests give a pretend issuer). jwks_source: settings -> JWKS, in place of fetching (the
        Google gateway: the set onedoorai jwks publishes; it never fetches). refresh: seconds a set is used before it is
        read again."""
        self.refresh = refresh
        self.issuers = issuers if isinstance(issuers, dict) else issuers_from(issuers)
        self.by_iss = {v["issuer"]: n for n, v in self.issuers.items()}
        self._fetch = fetch or _https_json
        self._jwks_source = jwks_source
        self.now = now
        self._lock = threading.Lock()
        self._keys = {}        # issuer name -> (jwks, fetched at)
        self._refetched = {}   # issuer name -> time of the last refetch for an unknown kid

    # ---- keys ----
    def _load(self, name):
        s = self.issuers[name]
        if self._jwks_source:
            return self._jwks_source(s)
        uri = s.get("jwks_uri") or self._fetch(s["issuer"] + "/.well-known/openid-configuration")["jwks_uri"]
        return self._fetch(uri)

    def _reload(self, name):
        """The issuer's keys, newly read; when that fails, the last good set (never none in place of a set), and with no
        set at all IdentityUnavailable (503, never a pass)."""
        try:
            jwks = self._load(name)
            if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
                raise ValueError("no keys")
        except Exception as e:
            last = self._keys.get(name)
            if last is None:
                raise IdentityUnavailable(f"the keys of issuer {name} are not available ({type(e).__name__})") from None
            self._keys[name] = (last[0], self.now())  # keep verifying with it; try again at the next period
            return last[0]
        self._keys[name] = (jwks, self.now())
        return jwks

    def _jwk(self, name, kid):
        with self._lock:
            jwks, at = self._keys.get(name, (None, 0.0))
            if jwks is None or self.now() - at > self.refresh:
                jwks = self._reload(name)
            found = [k for k in jwks.get("keys", []) if kid is None or k.get("kid") == kid]
            if not found and self.now() - self._refetched.get(name, -1e9) > 60:
                self._refetched[name] = self.now()
                jwks = self._reload(name)
                found = [k for k in jwks.get("keys", []) if kid is None or k.get("kid") == kid]
        if len(found) != 1:
            raise Unauthenticated("the token's key is not one of the issuer's keys")
        return found[0]

    # ---- the adapter ----
    def issuer_of(self, token):
        """The catalogue name of the token's issuer when it is allow-listed, else None. NOT verified: only for choosing
        the code path; verify() checks everything again."""
        try:
            return self.by_iss.get(unverified(token, 1).get("iss"))
        except Unauthenticated:
            return None

    def verify(self, token, audience):
        """audience: "door" or "keydesk" (the side asking: each issuer's own audience for that side is required)."""
        import jwt

        if audience not in SIDES:
            raise ValueError("audience is 'door' or 'keydesk'")
        head = unverified(token, 0)
        name = self.issuer_of(token)
        if name is None:
            raise Unauthenticated("the token's issuer is not allow-listed")
        s = self.issuers[name]
        want = s.get(SIDES[audience])
        if not want:
            raise Unauthenticated(f"issuer {name} is not accepted by the {audience}")
        alg = head.get("alg")
        if alg not in s["algorithms"]:
            raise Unauthenticated(f"the token's algorithm {alg!r} is not allowed for {name}")
        try:
            key = jwt.PyJWK(self._jwk(name, head.get("kid")), algorithm=alg)
            claims = jwt.decode(token, key, algorithms=[alg], audience=want, issuer=s["issuer"], leeway=s["leeway"],
                                options={"require": ["exp", "iat", "sub", "iss", "aud"], "verify_iat": False})
        except (Unauthenticated, IdentityUnavailable):
            raise
        except Exception as e:
            raise Unauthenticated(f"the token is not valid ({type(e).__name__})") from None
        longest = ENTRA_MAX_LIFETIME if s["kind"] == "entra" else MAX_LIFETIME
        if float(claims["exp"]) - float(claims["iat"]) > longest + s["leeway"]:
            raise Unauthenticated(f"the token lives longer than {longest // 60} minutes")
        if float(claims["iat"]) > self.now() + s["leeway"]:
            raise Unauthenticated("the token was issued in the future")
        if not str(claims.get("sub") or ""):
            raise Unauthenticated("the token has no subject")
        email = claims.get("email") if claims.get("email_verified") is True else None
        groups = claims.get("groups") or ()
        return Principal(subject=str(claims["sub"]), email=email,
                         groups=tuple(groups) if isinstance(groups, (list, tuple)) else (),
                         kind="unresolved", issuer=name, claims=dict(claims))


def groups_allowed(principal, settings):
    """D3: an issuer's `allowed_groups` only gates sign-in. True when none are set or one matches; never grants
    anything (team files stay the only source of membership, models, budgets and limits)."""
    allowed = settings.get("allowed_groups") or ()
    return not allowed or bool(set(allowed) & set(principal.groups))
