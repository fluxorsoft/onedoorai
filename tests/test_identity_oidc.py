"""1.1.6 D1: the oidc identity adapter against a pretend issuer with RSA and EC keys (no network)."""
import base64
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

try:
    import jwt
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
except ImportError:  # pragma: no cover
    jwt = None

from onedoorai.core.adapters import SettingsError, Unauthenticated  # noqa: E402

ISS = "https://idp.example.com/realms/acme"
SETTINGS = [{"name": "acme", "issuer": ISS, "door_audience": "onedoorai-door", "keydesk_audience": "onedoorai-keydesk"}]


class PretendIssuer:
    """Signs tokens and serves its JWKS; counts the fetches."""

    def __init__(self):
        self.rsa = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.ec = ec.generate_private_key(ec.SECP256R1())
        self.fetches = 0
        self.kids = {"r1": self.rsa, "e1": self.ec}

    def jwks(self):
        keys = []
        for kid, k in self.kids.items():
            alg = "RS256" if isinstance(k, rsa.RSAPrivateKey) else "ES256"
            algo = jwt.get_algorithm_by_name(alg)
            d = json.loads(algo.to_jwk(k.public_key()))
            keys.append({**d, "kid": kid, "alg": alg, "use": "sig"})
        return {"keys": keys}

    def fetch(self, url):
        self.fetches += 1
        if url.endswith("/.well-known/openid-configuration"):
            return {"issuer": ISS, "jwks_uri": ISS + "/protocol/openid-connect/certs"}
        return self.jwks()

    def token(self, alg="RS256", kid=None, lifetime=300, **claims):
        now = int(time.time())
        body = {"iss": ISS, "aud": "onedoorai-door", "sub": "svc-1", "iat": now, "exp": now + lifetime, **claims}
        body = {k: v for k, v in body.items() if v is not None}
        key = self.rsa if alg.startswith("RS") else self.ec
        return jwt.encode(body, key, algorithm=alg, headers={"kid": kid or ("r1" if alg.startswith("RS") else "e1")})


@unittest.skipIf(jwt is None, "PyJWT and cryptography are not installed (pip install onedoorai[oidc])")
class OidcIdentityTest(unittest.TestCase):
    def setUp(self):
        from onedoorai.adapters.identity.oidc import OidcIdentity

        self.idp = PretendIssuer()
        self.clock = [time.time()]
        self.oidc = OidcIdentity(SETTINGS, fetch=self.idp.fetch, now=lambda: self.clock[0])

    def ok(self, token, side="door"):
        return self.oidc.verify(token, side)

    def refused(self, token, side="door"):
        with self.assertRaises(Unauthenticated):
            self.oidc.verify(token, side)

    def test_valid_rs256_and_es256_are_accepted_and_nothing_is_decided_about_the_caller(self):
        for alg in ("RS256", "ES256"):
            p = self.ok(self.idp.token(alg))
            self.assertEqual((p.subject, p.issuer, p.kind), ("svc-1", "acme", "unresolved"))

    def test_the_issuer_must_match_exactly(self):
        self.refused(self.idp.token(iss=ISS + "/"))
        self.refused(self.idp.token(iss="https://other.example.com"))

    def test_the_audience_is_the_sides_own(self):
        self.refused(self.idp.token(aud="account"))
        self.refused(self.idp.token(aud="onedoorai-keydesk"))  # the key desk's audience at the door
        self.refused(self.idp.token(), side="keydesk")  # the door's audience at the key desk
        self.ok(self.idp.token(aud="onedoorai-keydesk"), side="keydesk")
        self.ok(self.idp.token(aud=["account", "onedoorai-door"]))

    def test_lifetime_and_times(self):
        self.refused(self.idp.token(exp=None))
        self.refused(self.idp.token(iat=None))
        self.refused(self.idp.token(lifetime=3700))
        self.ok(self.idp.token(lifetime=3600))
        now = int(time.time())
        self.refused(self.idp.token(iat=now - 400, exp=now - 61))
        self.ok(self.idp.token(iat=now - 300, exp=now - 30))
        self.refused(self.idp.token(nbf=now + 120))

    def test_entra_issuers_allow_ninety_minutes_and_no_more(self):
        from onedoorai.adapters.identity.oidc import OidcIdentity

        entra = OidcIdentity([{**SETTINGS[0], "kind": "entra"}], fetch=self.idp.fetch)
        entra.verify(self.idp.token(lifetime=3900), "door")  # 65 minutes: an Entra default
        entra.verify(self.idp.token(lifetime=5400), "door")
        with self.assertRaises(Unauthenticated):
            entra.verify(self.idp.token(lifetime=5500), "door")
        self.refused(self.idp.token(lifetime=3900))  # any other issuer keeps the one-hour cap

    def test_a_changed_signature_byte_is_refused(self):
        t = self.idp.token()
        head, body, sig = t.split(".")
        raw = bytearray(base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4)))
        raw[10] ^= 1
        self.refused(".".join([head, body, base64.urlsafe_b64encode(bytes(raw)).rstrip(b"=").decode()]))

    def test_none_and_hs256_are_refused_and_cannot_be_configured(self):
        from onedoorai.adapters.identity.oidc import OidcIdentity

        now = int(time.time())
        claims = {"iss": ISS, "aud": "onedoorai-door", "sub": "svc-1", "iat": now, "exp": now + 300}
        self.refused(jwt.encode(claims, None, algorithm="none"))
        pem = self.idp.rsa.public_key().public_bytes(
            __import__("cryptography.hazmat.primitives.serialization", fromlist=["x"]).Encoding.PEM,
            __import__("cryptography.hazmat.primitives.serialization", fromlist=["x"]).PublicFormat.SubjectPublicKeyInfo)
        forged = _hs256(claims, pem, kid="r1")  # the public key used as an HMAC secret
        self.refused(forged)
        for algs in (["none"], ["HS256"], ["RS256", "HS512"]):
            with self.assertRaises(SettingsError):
                OidcIdentity([{**SETTINGS[0], "algorithms": algs}], fetch=self.idp.fetch)

    def test_an_unknown_kid_refetches_once_a_minute(self):
        self.ok(self.idp.token())
        before = self.idp.fetches
        self.refused(self.idp.token(kid="rotated"))
        self.assertEqual(self.idp.fetches, before + 2)  # discovery and keys, once
        self.refused(self.idp.token(kid="rotated"))
        self.assertEqual(self.idp.fetches, before + 2)  # none within a minute
        self.idp.kids["rotated"] = self.idp.rsa  # the issuer rotates
        self.clock[0] += 61
        self.ok(self.idp.token(kid="rotated"))

    def test_the_subject_is_required(self):
        self.refused(self.idp.token(sub=None))
        self.refused(self.idp.token(sub=""))

    def test_an_email_counts_only_when_verified(self):
        self.assertIsNone(self.ok(self.idp.token(email="a@example.com")).email)
        self.assertEqual(self.ok(self.idp.token(email="a@example.com", email_verified=True)).email, "a@example.com")

    def test_settings_rules(self):
        from onedoorai.adapters.identity.oidc import issuers_from

        good = SETTINGS[0]
        for broken in ({**good, "keydesk_audience": "onedoorai-door"}, {**good, "issuer": "http://idp.example.com"},
                       {**good, "name": "a|b"}, {**good, "kind": "okta"}, {**good, "jwks_uri": "http://x/certs"},
                       {k: v for k, v in good.items() if k not in ("door_audience", "keydesk_audience")}):
            with self.assertRaises(SettingsError):
                issuers_from([broken])
        with self.assertRaises(SettingsError):
            issuers_from([good, good])

    def test_groups_only_gate_sign_in(self):
        from onedoorai.adapters.identity.oidc import groups_allowed

        p = self.ok(self.idp.token(groups=["eng"]))
        self.assertTrue(groups_allowed(p, {}))
        self.assertTrue(groups_allowed(p, {"allowed_groups": ["eng", "ops"]}))
        self.assertFalse(groups_allowed(p, {"allowed_groups": ["ops"]}))

    def test_an_issuer_not_listed_is_not_routed_here(self):
        self.assertIsNone(self.oidc.issuer_of("eyJhbGciOiJSUzI1NiJ9.eyJpc3MiOiJodHRwczovL2FjY291bnRzLmdvb2dsZS5jb20ifQ.x"))
        self.assertEqual(self.oidc.issuer_of(self.idp.token()), "acme")
        self.assertIsNone(self.oidc.issuer_of("not-a-token"))

    def test_keys_can_come_from_a_given_source(self):
        from onedoorai.adapters.identity.oidc import OidcIdentity

        seen = []
        o = OidcIdentity(SETTINGS, jwks_source=lambda s: seen.append(s["name"]) or self.idp.jwks(),
                         fetch=lambda url: self.fail("no fetch when keys are given"))
        self.assertEqual(o.verify(self.idp.token(), "door").subject, "svc-1")
        self.assertEqual(seen, ["acme"])


def _hs256(claims, secret, kid):
    import hashlib
    import hmac

    def b64(b):
        return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    head = b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": kid}).encode())
    body = b64(json.dumps(claims).encode())
    sig = hmac.new(secret, f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{b64(sig)}"


if __name__ == "__main__":
    unittest.main()
