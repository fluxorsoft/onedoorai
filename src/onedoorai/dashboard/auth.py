"""Sign-in at the front door only (founder decision 5): the open dashboard has no roles; everyone signed in sees every
page. The app checks that the front door did its job, and refuses a request it cannot tie to a signed-in person.

  DASHBOARD_AUTH   who signs people in                      what the app checks on every request (but /healthz)
  iap              Identity-Aware Proxy (Google edition)    the signed IAP header (x-goog-iap-jwt-assertion), verified
                                                            with the `google` identity adapter: signature, issuer,
                                                            audience (DASHBOARD_IAP_AUDIENCE), expiry
  identity         any front door that passes a signed      the token in DASHBOARD_TOKEN_HEADER (default Authorization,
                   token                                    "Bearer" taken off), verified by the identity adapter named
                                                            in DASHBOARD_IDENTITY against DASHBOARD_AUDIENCE
  proxy            an OIDC proxy (oauth2-proxy or similar)  the request comes from the proxy (DASHBOARD_PROXY_FROM: its
                                                            addresses or networks) and carries the user header it sets
                                                            (DASHBOARD_USER_HEADER, default X-Forwarded-Email). The
                                                            dashboard must be reachable through the proxy only
  none             nobody: for one person on their own      the dashboard listens on a loopback address only, and every
                   machine                                  request comes from one; refused when bound to any other

A refusal is 401 (no or a bad sign-in) or 403 (not from the proxy). Tokens are never logged or shown.
"""
import ipaddress
from dataclasses import dataclass, field

MODES = ("iap", "identity", "proxy", "none")
IAP_HEADER = "x-goog-iap-jwt-assertion"


class Refused(Exception):
    def __init__(self, status, why):
        super().__init__(why)
        self.status, self.why = status, why


def _alg(token):
    import base64
    import json

    try:
        head = token.split(".")[0]
        return json.loads(base64.urlsafe_b64decode(head + "=" * (-len(head) % 4))).get("alg")
    except Exception:
        return None


def loopback(host):
    host = (host or "").strip("[]")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass
class Auth:
    mode: str
    audience: str = None
    header: str = None
    identity: object = None
    networks: list = field(default_factory=list)

    def who(self, headers, client_host):
        """The signed-in person (an email or subject), or raises Refused."""
        if self.mode == "none":
            if not loopback(client_host):
                raise Refused(403, "this dashboard has no sign-in and answers its own machine only")
            return "local"
        if self.mode == "proxy":
            try:
                addr = ipaddress.ip_address((client_host or "").strip("[]"))
            except ValueError:
                raise Refused(403, "the request did not come from the sign-in proxy") from None
            if not any(addr in n for n in self.networks):
                raise Refused(403, "the request did not come from the sign-in proxy")
            user = (headers.get(self.header) or "").strip()
            if not user:
                raise Refused(401, "the sign-in proxy named nobody")
            return user[:200]
        token = headers.get(self.header) or ""
        if self.header.lower() == "authorization":
            token = token[7:] if token[:7].lower() == "bearer " else ""
        if not token:
            raise Refused(401, "not signed in")
        if self.mode == "iap" and _alg(token) != "ES256":  # IAP signs with ES256; a Google ID token is not an IAP assertion
            raise Refused(401, "the sign-in could not be verified")
        from ..core.adapters import AdapterError

        try:
            p = self.identity.verify(token, self.audience)
        except AdapterError:
            raise Refused(401, "the sign-in could not be verified") from None
        except Exception:
            raise Refused(401, "the sign-in could not be verified") from None
        return (p.email or p.subject)[:200]


def make(mode, *, host, audience=None, identity_name=None, token_header=None, proxy_from=None, user_header=None,
         identity=None):
    """The Auth for a mode, or ValueError saying what is missing. host: the address the dashboard listens on."""
    mode = (mode or "none").strip().lower()
    if mode not in MODES:
        raise ValueError(f"DASHBOARD_AUTH is one of {', '.join(MODES)}")
    if mode == "none":
        if not loopback(host):
            raise ValueError(f"DASHBOARD_AUTH=none only on a loopback address (127.0.0.1, ::1), not {host}: put the "
                             "dashboard behind a sign-in (iap, identity or proxy)")
        return Auth("none")
    if mode == "proxy":
        if not proxy_from:
            raise ValueError("DASHBOARD_AUTH=proxy needs DASHBOARD_PROXY_FROM: the sign-in proxy's addresses or networks")
        try:
            networks = [ipaddress.ip_network(x.strip(), strict=False) for x in str(proxy_from).split(",") if x.strip()]
        except ValueError as e:
            raise ValueError(f"DASHBOARD_PROXY_FROM: {e}") from None
        return Auth("proxy", header=user_header or "X-Forwarded-Email", networks=networks)
    if not audience:
        raise ValueError(f"DASHBOARD_AUTH={mode} needs the audience its tokens are made for "
                         + ("(DASHBOARD_IAP_AUDIENCE: /projects/<number>/global/backendServices/<id>)" if mode == "iap"
                            else "(DASHBOARD_AUDIENCE)"))
    if identity is None:
        from ..core.adapters import load

        identity = load("identity", "google" if mode == "iap" else (identity_name or "google"))
    return Auth(mode, audience=audience, identity=identity,
                header=IAP_HEADER if mode == "iap" else (token_header or "Authorization"))
