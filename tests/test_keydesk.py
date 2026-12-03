"""1.1.6 D2: the key desk, with a pretend issuer, a pretend key store and a pretend audit store (no network)."""
import asyncio
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from test_identity_oidc import ISS, PretendIssuer, jwt  # noqa: E402

TENANT = "00000000-0000-0000-0000-0000000000aa"
ENTRA = f"https://login.microsoftonline.com/{TENANT}/v2.0"
ISSUERS = [
    {"name": "acme", "issuer": ISS, "door_audience": "onedoorai-door", "keydesk_audience": "onedoorai-keydesk",
     "single_tenant": True},
]
MEMBERS = {
    "orders": {"project": "orders-project", "members": [
        {"handle": "dev-one", "id": "", "identity": {"issuer": "acme", "subject": "kc-1"}},
        {"handle": "ann", "id": "ann@example.com", "email": "ann@example.com"},
        {"handle": "bob", "id": "", "identity": {"issuer": "acme", "subject": "kc-bob"}, "email": "bob@example.com"},
    ]},
    "support": {"project": "support-project", "members": [
        {"handle": "dev-one", "id": "", "identity": {"issuer": "acme", "subject": "kc-1"}},
    ]},
}
KEYS = {("orders", "dev-one"): "sk-orders-dev-one", ("orders", "ann"): "sk-orders-ann", ("orders", "bob"): "sk-orders-bob",
        ("support", "dev-one"): "sk-support-dev-one"}


@unittest.skipIf(jwt is None, "PyJWT and cryptography are not installed (pip install onedoorai[oidc])")
class KeyDeskTest(unittest.TestCase):
    def setUp(self):
        from onedoorai.adapters.identity.oidc import OidcIdentity
        from onedoorai.keydesk import KeyDesk

        self.idp = PretendIssuer()
        self.audit, self.fail_audit = [], False
        self.clock = [1_000_000.0]

        def put(alias, run_id, files):
            if self.fail_audit:
                raise OSError("store down")
            self.audit.append((alias, run_id, json.loads(files["event.json"])))
        self.oidc = OidcIdentity(ISSUERS, fetch=self.idp.fetch)
        self.desk = KeyDesk(ISSUERS, MEMBERS, lambda t, p, h: KEYS.get((t, h)), put, oidc=self.oidc, now=lambda: self.clock[0])
        self.out = io.StringIO()

    def ask(self, body=None, client="10.0.0.1", **claims):
        claims.setdefault("aud", "onedoorai-keydesk")
        with contextlib.redirect_stdout(self.out):
            return self.desk.retrieve(self.idp.token(**claims), body, client)

    def test_a_member_by_issuer_and_subject_gets_their_own_key(self):
        self.assertEqual(self.ask({"team": "orders"}, sub="kc-1"), (200, {"key": "sk-orders-dev-one", "team": "orders", "member": "dev-one"}))
        self.assertEqual(self.audit[-1][2]["event"], "keydesk.retrieve")

    def test_an_unverified_email_is_never_sufficient(self):
        self.assertEqual(self.ask(sub="x", email="ann@example.com")[0], 403)
        self.assertEqual(self.ask(sub="x", email="ann@example.com", email_verified=False)[0], 403)
        self.assertEqual(self.ask(sub="x", email="ann@example.com", email_verified=True)[1]["key"], "sk-orders-ann")

    def test_email_matching_needs_a_single_tenant_issuer(self):
        from onedoorai.keydesk import KeyDesk

        multi = [{**ISSUERS[0], "single_tenant": False}]
        desk = KeyDesk(multi, MEMBERS, lambda t, p, h: KEYS.get((t, h)), lambda *a: None, oidc=self.oidc)
        with contextlib.redirect_stdout(self.out):
            self.assertEqual(desk.retrieve(self.idp.token(aud="onedoorai-keydesk", sub="x", email="ann@example.com",
                                                          email_verified=True), None, "c")[0], 403)

    def test_never_by_email_for_a_member_with_an_identity(self):
        # bob has an identity: his email alone never matches, even verified
        self.assertEqual(self.ask(sub="someone-else", email="bob@example.com", email_verified=True)[0], 403)

    def test_a_changed_email_still_matches_by_subject(self):
        self.assertEqual(self.ask(sub="kc-bob", email="robert@example.com", email_verified=True)[1]["key"], "sk-orders-bob")

    def test_subject_and_email_pointing_at_different_members_are_refused_and_audited(self):
        code, _ = self.ask(sub="kc-bob", email="ann@example.com", email_verified=True)
        self.assertEqual(code, 403)
        self.assertEqual(self.audit[-1][2]["event"], "keydesk.refuse")
        self.assertIn("different members", self.audit[-1][2]["reason"])

    def test_a_body_naming_another_member_is_ignored(self):
        code, answer = self.ask({"team": "orders", "member": "ann", "handle": "ann"}, sub="kc-1")
        self.assertEqual(answer["key"], "sk-orders-dev-one")

    def test_a_member_of_two_teams_names_the_team(self):
        self.assertEqual(self.ask(sub="kc-1")[0], 400)
        self.assertEqual(self.ask({"team": "support"}, sub="kc-1")[1]["key"], "sk-support-dev-one")
        self.assertEqual(self.ask({"team": "payments"}, sub="kc-1")[0], 403)

    def test_an_agents_token_is_refused(self):
        self.assertEqual(self.ask(aud="onedoorai-door", sub="svc-1")[0], 401)  # the door's audience
        self.assertEqual(self.ask(sub="svc-1")[0], 403)  # the key desk's audience: no member

    def test_a_missing_subject_is_401(self):
        self.assertEqual(self.ask(sub=None)[0], 401)

    def test_the_eleventh_retrieval_in_an_hour_is_429(self):
        for _ in range(10):
            self.assertEqual(self.ask({"team": "orders"}, sub="kc-1")[0], 200)
        self.assertEqual(self.ask({"team": "orders"}, sub="kc-1")[0], 429)
        self.clock[0] += 3601
        self.assertEqual(self.ask({"team": "orders"}, sub="kc-1")[0], 200)

    def test_the_thirty_first_request_a_minute_from_one_address_is_429(self):
        for i in range(30):
            self.ask(sub=f"x{i}")
        self.assertEqual(self.ask(sub="kc-1")[0], 429)
        self.assertEqual(self.ask({"team": "orders"}, client="10.0.0.2", sub="kc-1")[0], 200)

    def test_no_audit_object_no_key(self):
        self.fail_audit = True
        self.assertEqual(self.ask({"team": "orders"}, sub="kc-1"), (503, {"error": "the audit record could not be written; no key is returned"}))

    def test_groups_only_gate_sign_in(self):
        from onedoorai.keydesk import KeyDesk

        gated = [{**ISSUERS[0], "allowed_groups": ["llm-users"]}]
        desk = KeyDesk(gated, MEMBERS, lambda t, p, h: KEYS.get((t, h)), lambda *a: None, oidc=self.oidc)
        with contextlib.redirect_stdout(self.out):
            t = self.idp.token(aud="onedoorai-keydesk", sub="kc-1", groups=["eng"])
            self.assertEqual(desk.retrieve(t, {"team": "orders"}, "c")[0], 403)
            t = self.idp.token(aud="onedoorai-keydesk", sub="kc-1", groups=["llm-users"])
            self.assertEqual(desk.retrieve(t, {"team": "orders"}, "c")[1]["key"], "sk-orders-dev-one")

    def test_no_key_or_token_in_any_output(self):
        tokens = [self.idp.token(aud="onedoorai-keydesk", sub=s) for s in ("kc-1", "kc-bob", "nobody")]
        with contextlib.redirect_stdout(self.out):
            for t in tokens:
                self.desk.retrieve(t, {"team": "orders"}, "c")
            self.desk.retrieve(tokens[0][:-4] + "AAAA", None, "c")
        everything = self.out.getvalue() + json.dumps([a[2] for a in self.audit])
        for secret in list(KEYS.values()) + tokens:
            self.assertNotIn(secret, everything)
        self.assertIn("keydesk.retrieve", everything)
        self.assertIn("keydesk.refuse", everything)


@unittest.skipIf(jwt is None, "PyJWT and cryptography are not installed (pip install onedoorai[oidc])")
class EntraMatchingTest(unittest.TestCase):
    def setUp(self):
        from onedoorai.core.adapters import Principal

        self.P = Principal
        self.issuer = {"name": "entra", "issuer": ENTRA, "kind": "entra", "single_tenant": True}
        self.members = {"orders": {"members": [{"handle": "dev", "id": "", "identity": {"issuer": "entra", "subject": "oid-1"},
                                                "email": "dev@example.com"},
                                               {"handle": "eve", "id": "", "email": "eve@example.com"}]}}

    def who(self, **claims):
        from onedoorai.keydesk import match

        p = self.P(subject=claims.pop("sub", "per-app-sub"), email=claims.get("email") if claims.get("email_verified") else None,
                   kind="unresolved", issuer="entra", claims=claims)
        return [m["handle"] for _, m in match(p, self.issuer, self.members)]

    def test_by_object_id_and_tenant_never_by_sub(self):
        self.assertEqual(self.who(oid="oid-1", tid=TENANT), ["dev"])
        self.assertEqual(self.who(oid="oid-1", tid="other-tenant"), [])
        self.assertEqual(self.who(sub="oid-1", tid=TENANT), [])

    def test_the_same_email_from_a_different_tenant_is_refused(self):
        # an email match counts only for the issuer the token verified against; a token from another tenant never gets
        # here (its issuer differs) and the verified email of this tenant matches only members without an identity
        self.assertEqual(self.who(oid="x", tid=TENANT, email="eve@example.com", email_verified=True), ["eve"])
        self.assertEqual(self.who(oid="x", tid=TENANT, email="eve@example.com"), [])


class ServiceTest(unittest.TestCase):
    def test_it_does_not_start_without_issuers_or_with_privileged_settings(self):
        from onedoorai import keydesk

        with self.assertRaises(SystemExit):
            keydesk.KeyDesk([{"name": "x", "issuer": "https://x.example.com", "door_audience": "d"}], {}, None, None)
        for env in ({"LITELLM_MASTER_KEY": "sk-x", "AUDIT_STORE": "files"}, {"DATABASE_URL": "postgresql://x", "AUDIT_STORE": "files"},
                    {"KEYDESK_ISSUERS": json.dumps(ISSUERS)}):
            with mock.patch.dict(os.environ, env, clear=True), self.assertRaises(SystemExit):
                keydesk.from_environment()

    def test_people_and_agents_never_meet(self):
        # the key desk reads team members only, never the agents' map; the agent path reads the map only
        import onedoorai.keydesk as kd
        import onedoorai.litellm.identity as ident

        desk_src = open(kd.__file__, encoding="utf-8").read()
        for forbidden in ("AGENTS_SECRET", "litellm.identity", "Identities", "agents_map"):
            self.assertNotIn(forbidden, desk_src)
        self.assertNotIn("keydesk", open(ident.__file__, encoding="utf-8").read())

    def test_one_route_only(self):
        from onedoorai.keydesk import KeyDesk

        desk = KeyDesk.__new__(KeyDesk)
        desk.retrieve = lambda token, body, client: (200, {"ok": True})

        async def call(method, path, query=b""):
            sent = []

            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(m):
                sent.append(m)
            await KeyDesk.__call__(desk, {"type": "http", "method": method, "path": path, "query_string": query,
                                          "headers": [], "client": ("127.0.0.1", 1)}, receive, send)
            return sent[0]["status"]
        self.assertEqual(asyncio.run(call("POST", "/keydesk/v1/key")), 200)
        for method, path, q in (("GET", "/keydesk/v1/key", b""), ("POST", "/keydesk/v1/keys", b""), ("GET", "/keydesk/v1/members", b""),
                                ("POST", "/keydesk/v1/key", b"member=ann"), ("POST", "/keydesk/v1/key/ann", b"")):
            self.assertEqual(asyncio.run(call(method, path, q)), 404, (method, path, q))


if __name__ == "__main__":
    unittest.main()
