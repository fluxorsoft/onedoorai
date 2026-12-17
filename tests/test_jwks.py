"""1.1.6 D12 and D4: onedoorai jwks publishes allow-listed issuers' keys (checked, rotated, atomic, pruned), and the
Google gateway verifies agents' tokens against the published set only (no network, 503 when there is none)."""
import datetime
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from test_identity_oidc import ISS, SETTINGS, PretendIssuer, jwt  # noqa: E402

from onedoorai import jwks as jw  # noqa: E402

NOW = datetime.datetime(2026, 12, 10, 12, 0, tzinfo=datetime.timezone.utc)
ISSUER = {"name": "acme", "issuer": ISS, "door_audience": "onedoorai-door", "algorithms": ("RS256", "ES256")}
DISCOVERY = ISS + "/.well-known/openid-configuration"
CERTS = ISS + "/protocol/openid-connect/certs"


class Store:
    def __init__(self):
        self.versions = []
        self.pruned = []

    def read(self, name):
        return self.versions[-1] if self.versions else None

    def write(self, name, value):
        self.versions.append(value)

    def prune(self, name, keep):
        self.pruned.append(keep)


@unittest.skipIf(jwt is None, "PyJWT and cryptography are not installed (pip install onedoorai[oidc])")
class RefresherTest(unittest.TestCase):
    def setUp(self):
        self.idp = PretendIssuer()
        self.got = []
        self.answers = {}

    def get(self, url):
        self.got.append(url)
        if url in self.answers:
            return self.answers[url]
        return json.dumps(self.idp.fetch(url)).encode()

    def refresh(self, store, now=NOW):
        return jw.refresh(dict(ISSUER), store, self.get, now)

    def test_publishes_the_checked_set_once_and_nothing_when_unchanged(self):
        s = Store()
        self.assertEqual(self.refresh(s)[0], "published")
        self.assertEqual(sorted(k["kid"] for k in json.loads(s.versions[-1])["keys"]), ["e1", "r1"])
        self.assertEqual(self.refresh(s, NOW + datetime.timedelta(hours=1))[0], "unchanged")
        self.assertEqual(len(s.versions), 1)
        self.assertEqual(s.pruned, [10])

    def test_only_allow_listed_issuers_are_fetched(self):
        s, lines = Store(), []
        jw.run([dict(ISSUER)], s, self.get, NOW, say=lambda x, flush=False: lines.append(json.loads(x)))
        self.assertEqual(self.got, [DISCOVERY, CERTS])
        self.assertEqual(lines[0]["result"], "published")

    def test_broken_answers_publish_nothing(self):
        good = self.idp.jwks()["keys"]
        cases = {
            "not json": b"{not json",
            "no keys": json.dumps({"keys": []}).encode(),
            "a private part": json.dumps({"keys": [{**good[0], "d": "secret"}]}).encode(),
            "an HMAC key": json.dumps({"keys": [{"kty": "oct", "kid": "h", "k": "c2VjcmV0"}]}).encode(),
            "an encryption key only": json.dumps({"keys": [{**good[0], "use": "enc"}]}).encode(),
            "an encryption key with a private part": json.dumps({"keys": good + [{**good[0], "kid": "e", "use": "enc", "d": "x"}]}).encode(),
            "another use": json.dumps({"keys": [{**good[0], "use": "wrap"}]}).encode(),
            "an alg not allowed": json.dumps({"keys": [{**good[0], "alg": "RS512"}]}).encode(),
            "no kid": json.dumps({"keys": [{k: v for k, v in good[0].items() if k != "kid"}]}).encode(),
            "65 KB": json.dumps({"keys": good, "pad": "x" * 65 * 1024}).encode(),
        }
        for why, body in cases.items():
            with self.subTest(why):
                s, lines = Store(), []
                self.answers = {CERTS: body}
                code = jw.run([dict(ISSUER)], s, self.get, NOW, say=lambda x, flush=False: lines.append(json.loads(x)))
                self.assertEqual((code, s.versions, lines[0]["result"]), (1, [], "failed"))

    def test_keycloaks_encryption_key_is_left_out_and_the_signing_key_published(self):
        # found live (1.1.6, Keycloak 26.4.7): a default realm serves an RSA-OAEP key (use enc) beside its signing key
        good = self.idp.jwks()["keys"]
        enc = {**good[0], "kid": "enc-1", "use": "enc", "alg": "RSA-OAEP"}
        s, lines = Store(), []
        self.answers = {CERTS: json.dumps({"keys": good + [enc]}).encode()}
        self.assertEqual(jw.run([dict(ISSUER)], s, self.get, NOW, say=lambda x, flush=False: lines.append(json.loads(x))), 0)
        published = json.loads(s.versions[-1])["keys"]
        self.assertEqual([k["kid"] for k in published], [k["kid"] for k in good])
        self.assertEqual((lines[0]["result"], lines[0]["keys"], lines[0]["skipped_enc"]), ("published", len(good), 1))

    def test_a_discovery_naming_another_issuer_or_an_http_jwks_is_refused(self):
        for doc in ({"issuer": "https://evil.example.com", "jwks_uri": CERTS}, {"issuer": ISS, "jwks_uri": "http://idp.example.com/certs"}):
            self.answers = {DISCOVERY: json.dumps(doc).encode()}
            with self.assertRaises(jw.Refused):
                self.refresh(Store())

    def test_a_redirect_to_another_host_is_refused(self):
        import urllib.request

        handler = jw._SameHost()
        req = urllib.request.Request("https://idp.example.com/certs")
        with self.assertRaises(jw.Refused):
            handler.redirect_request(req, None, 302, "Found", {}, "https://elsewhere.example.com/certs")
        with self.assertRaises(jw.Refused):
            handler.redirect_request(req, None, 302, "Found", {}, "http://idp.example.com/certs")
        with self.assertRaises(jw.Refused):
            jw.https_get("http://idp.example.com/certs")

    def test_rotation_keeps_the_old_key_for_7_days(self):
        s = Store()
        self.refresh(s)
        del self.idp.kids["r1"]  # the issuer rotates r1 out
        self.assertEqual(self.refresh(s, NOW + datetime.timedelta(hours=1))[0], "published")
        doc = json.loads(s.versions[-1])
        self.assertEqual(sorted(k["kid"] for k in doc["keys"]), ["e1", "r1"])
        self.assertIn("retired_at", [k for k in doc["keys"] if k["kid"] == "r1"][0])
        self.assertEqual(self.refresh(s, NOW + datetime.timedelta(days=3))[0], "unchanged")
        self.assertEqual(self.refresh(s, NOW + datetime.timedelta(days=7, hours=2))[0], "published")
        self.assertEqual([k["kid"] for k in json.loads(s.versions[-1])["keys"]], ["e1"])

    def test_the_store_destroys_versions_beyond_the_newest_10(self):
        calls = []

        def call(url, body=None, method=None):
            calls.append(url)
            if url.endswith("/versions?pageSize=100"):
                return {"versions": [{"name": f"projects/p/secrets/llm-jwks-acme/versions/{n}", "state": "ENABLED"} for n in range(1, 13)]}
            return {}
        store = jw.SecretStore("p", "llm-jwks-", token=lambda: "t")
        with mock.patch.object(store, "_call", call):
            store.prune("acme", 10)
        self.assertEqual([c.rsplit("/", 1)[-1] for c in calls if c.endswith(":destroy")], ["2:destroy", "1:destroy"])


@unittest.skipIf(jwt is None, "PyJWT and cryptography are not installed (pip install onedoorai[oidc])")
class GatewayPublishedKeysTest(unittest.TestCase):
    """D4: the gateway verifies against the published set; it never fetches from the issuer."""

    def setUp(self):
        from onedoorai.adapters.identity.oidc import OidcIdentity
        from onedoorai.litellm.identity import published_jwks

        self.idp = PretendIssuer()
        self.published = {"llm-jwks-acme": json.dumps({"keys": self.idp.jwks()["keys"], "fetched_at": "x"})}
        self.reads = []
        import time

        self.clock = [time.time()]

        def read(where, secret):
            self.reads.append((where, secret))
            if self.published is None:
                raise OSError("Secret Manager is not reachable")
            return self.published.get(secret)

        def no_network(url):
            raise AssertionError(f"the gateway fetched {url}")
        self.oidc = OidcIdentity(SETTINGS, fetch=no_network, jwks_source=published_jwks("example-project/llm-jwks-", read),
                                 now=lambda: self.clock[0], refresh=300)

    def test_a_published_key_verifies_from_the_platform_project(self):
        self.assertEqual(self.oidc.verify(self.idp.token(), "door").subject, "svc-1")
        self.assertEqual(self.reads, [("example-project", "llm-jwks-acme")])

    def test_an_unknown_kid_is_refused_without_a_network_call(self):
        from onedoorai.core.adapters import Unauthenticated

        self.idp.kids["r9"] = self.idp.rsa
        with self.assertRaises(Unauthenticated):
            self.oidc.verify(self.idp.token(kid="r9"), "door")

    def test_nothing_published_is_503_never_a_pass(self):
        from onedoorai.core.adapters import IdentityUnavailable

        self.published = {}
        with self.assertRaises(IdentityUnavailable):
            self.oidc.verify(self.idp.token(), "door")

    def test_the_store_down_keeps_the_last_set_and_never_accepts_an_unsigned_token(self):
        from onedoorai.core.adapters import Unauthenticated

        self.oidc.verify(self.idp.token(), "door")
        self.published = None
        self.clock[0] += 600  # past the 5-minute refresh: the read fails, the last set is kept
        self.assertEqual(self.oidc.verify(self.idp.token(), "door").subject, "svc-1")
        unsigned = jwt.encode({"iss": ISS, "aud": "onedoorai-door", "sub": "svc-1", "iat": 1, "exp": 2 ** 31}, None, algorithm="none")
        with self.assertRaises(Unauthenticated):
            self.oidc.verify(unsigned, "door")

    def test_the_filter_answers_503_identity_unavailable_and_a_google_agent_is_unaffected(self):
        from onedoorai.litellm.identity import Identities, Unavailable

        self.published = {}
        ids = Identities(None, "platform/agents", read_map=lambda: json.dumps({"svc@example-project.iam.gserviceaccount.com": {"key": "sk-g", "agent": "g"}}),
                         oidc=self.oidc)
        with self.assertRaises(Unavailable):
            ids.key_for(self.idp.token())
        with mock.patch.object(Identities, "_google_key", lambda self, t: ("sk-g", {"agent": "g"})):
            self.assertEqual(ids.key_for("google.not-an-oidc.token")[0], "sk-g")


class GuardTest(unittest.TestCase):
    def test_the_filter_maps_unavailable_to_503(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "src", "onedoorai", "litellm", "guard.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('except Unavailable:', src)
        self.assertIn('refuse(send, 503, "identity_unavailable")', src)


if __name__ == "__main__":
    unittest.main()


class DictKeyStore:
    """A key store adapter's read and write, as aws-secrets-manager offers them (<prefix>/<where>/<secret>)."""

    def __init__(self):
        self.secrets = {}

    def read(self, where, secret):
        return self.secrets.get(f"{where}/{secret}")

    def write(self, where, value, secret="llm-gateway-key"):
        self.secrets[f"{where}/{secret}"] = value


@unittest.skipIf(jwt is None, "PyJWT and cryptography are not installed (pip install onedoorai[oidc])")
class AwsPublishedKeysTest(unittest.TestCase):
    """The AWS edition: the job publishes through the key store adapter to jwks/<issuer>, and the door reads the same
    place through AGENT_JWKS_PREFIX=jwks/ (no internet route at the door)."""

    def test_the_job_writes_where_the_door_reads(self):
        from onedoorai.adapters.identity.oidc import OidcIdentity
        from onedoorai.litellm.identity import published_jwks

        idp, keys = PretendIssuer(), DictKeyStore()
        store = jw.KeyStoreJwks(keys, "jwks")
        self.assertEqual(jw.refresh(dict(ISSUER), store, lambda url: json.dumps(idp.fetch(url)).encode(), NOW)[0], "published")
        self.assertEqual(list(keys.secrets), ["jwks/acme"])

        def no_network(url):
            raise AssertionError(f"the door fetched {url}")
        oidc = OidcIdentity(SETTINGS, fetch=no_network, jwks_source=published_jwks("jwks/", keys.read), refresh=300)
        self.assertEqual(oidc.verify(idp.token(), "door").subject, "svc-1")

    def test_main_uses_the_key_store_when_there_is_no_google_project(self):
        keys = DictKeyStore()
        env = {"JWKS_ISSUERS": json.dumps([ISSUER]), "KEY_STORE": "aws-secrets-manager", "JWKS_PREFIX": "jwks/"}
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.dict(os.environ, {"JWKS_PROJECT": ""}), \
                mock.patch("onedoorai.core.adapters.load", return_value=keys) as load, \
                mock.patch.object(jw, "run", return_value=0) as run:
            self.assertEqual(jw.main(), 0)
        load.assert_called_once_with("key_store", "aws-secrets-manager")
        store = run.call_args[0][1]
        self.assertIsInstance(store, jw.KeyStoreJwks)
        self.assertEqual((store.store, store.where), (keys, "jwks"))
