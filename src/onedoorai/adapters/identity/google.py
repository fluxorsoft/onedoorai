"""Google sign-in: the identity of the Google Cloud edition (needs google-auth and cryptography, as in the gateway image).

verify(token, audience) takes either
- a Google ID token (RS256; issuer accounts.google.com), as agents and the runner send to the door, or
- an IAP assertion (ES256; issuer https://cloud.google.com/iap; the x-goog-iap-jwt-assertion header), as a page behind
  Identity-Aware Proxy receives,
checks the signature against Google's published keys, the issuer, the audience and the expiry, and gives the Principal.
Anything else raises Unauthenticated (401). The keys are fetched with the standard library and kept for an hour.
"""
import base64
import json
import threading
import time
import urllib.request

from ...core.adapters import Principal, Unauthenticated

ID_CERTS = "https://www.googleapis.com/oauth2/v1/certs"
IAP_KEYS = "https://www.gstatic.com/iap/verify/public_key"
ID_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}
IAP_ISSUER = "https://cloud.google.com/iap"


def _get(url):
    return json.load(urllib.request.urlopen(url, timeout=10))


def _header(token):
    try:
        head = token.split(".")[0]
        return json.loads(base64.urlsafe_b64decode(head + "=" * (-len(head) % 4)))
    except Exception:
        raise Unauthenticated("the token is not a signed token") from None


class GoogleIdentity:
    name = "google"
    cloud = "gcp"  # the cloud it belongs to (shown by the dashboard; None: any cloud)

    def __init__(self, fetch=None, now=time.time):
        self._fetch = fetch or _get  # url -> {key id: certificate or public key (PEM)}
        self.now = now
        self._lock = threading.Lock()
        self._keys = {}  # url -> (keys, until)

    def keys(self, url):
        with self._lock:
            keys, until = self._keys.get(url, ({}, 0.0))
            if self.now() > until:
                keys = self._fetch(url)
                self._keys[url] = (keys, self.now() + 3600)
            return keys

    def verify(self, token, audience):
        from google.auth import jwt

        iap = _header(token or "").get("alg") == "ES256"
        try:
            claims = jwt.decode(token, certs=self.keys(IAP_KEYS if iap else ID_CERTS), audience=audience)
        except Exception as e:
            raise Unauthenticated(f"the token is not valid ({type(e).__name__})") from None
        if claims.get("iss") not in ({IAP_ISSUER} if iap else ID_ISSUERS):
            raise Unauthenticated("the token is not from Google")
        email = claims.get("email")
        if not email or claims.get("email_verified") is False:
            raise Unauthenticated("the token carries no verified Google identity")
        kind = "agent" if email.endswith(".gserviceaccount.com") else "person"
        groups = tuple(claims.get("groups") or ())
        return Principal(subject=str(claims.get("sub") or email), email=email, groups=groups, kind=kind)
