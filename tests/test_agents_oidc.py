"""1.1.6 D1: agents by OIDC at the door (the agent path), their own keys and models, and the stop switch."""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from test_identity_oidc import ISS, SETTINGS, PretendIssuer, jwt  # noqa: E402
from test_keys import FakeAdmin, wanted  # noqa: E402

from onedoorai import keys  # noqa: E402

GOOGLE_EMAIL = "svc-1@example-project.iam.gserviceaccount.com"
MAP = {
    "oidc|acme|svc-1": {"key": "sk-billing", "team": "orders", "agent": "billing"},
    "oidc|acme|svc-stopped": {"key": "sk-stopped", "team": "orders", "agent": "paused", "stopped": True},
    GOOGLE_EMAIL: {"key": "sk-google", "team": "orders", "agent": "triage"},
}


@unittest.skipIf(jwt is None, "PyJWT and cryptography are not installed (pip install onedoorai[oidc])")
class AgentPathTest(unittest.TestCase):
    def setUp(self):
        from onedoorai.adapters.identity.oidc import OidcIdentity
        from onedoorai.litellm.identity import Identities

        self.idp = PretendIssuer()
        self.reads = []
        self.map_text = json.dumps(MAP)
        self.clock = [1000.0]

        def read():
            self.reads.append(self.clock[0])
            if self.map_text is None:
                raise OSError("the key store is not reachable")
            return self.map_text
        oidc = OidcIdentity(SETTINGS, fetch=self.idp.fetch)
        self.ids = Identities(None, "platform/agents", read_map=read, now=lambda: self.clock[0], oidc=oidc)

    def key(self, **claims):
        return self.ids.key_for(self.idp.token(**claims))

    def test_a_known_agent_gets_its_own_key_never_the_team_key(self):
        key, who = self.key()
        self.assertEqual((key, who["agent"]), ("sk-billing", "billing"))

    def test_a_subject_not_in_the_map_is_refused(self):
        with self.assertRaises(ValueError):
            self.key(sub="svc-unknown")

    def test_a_stopped_agent_is_refused(self):
        with self.assertRaises(ValueError) as e:
            self.key(sub="svc-stopped")
        self.assertIn("stopped", str(e.exception))

    def test_no_email_matching(self):
        # an OIDC token whose email is a Google agent's and whose subject is not in the map: refused
        with self.assertRaises(ValueError):
            self.key(sub="someone", email=GOOGLE_EMAIL, email_verified=True)

    def test_a_persons_token_with_the_doors_audience_is_refused(self):
        with self.assertRaises(ValueError):
            self.key(sub="ann", email="ann@example.com", email_verified=True)

    def test_an_unknown_issuer_is_refused_as_such_where_there_are_no_google_agents(self):
        with self.assertRaises(ValueError) as e:
            self.key(iss="https://unknown-issuer.example.com/realms/acme")
        self.assertEqual(str(e.exception), "the token's issuer is not an allowed issuer here")

    def test_the_keydesk_audience_is_refused_at_the_door(self):
        with self.assertRaises(ValueError):
            self.key(aud="onedoorai-keydesk")

    def test_the_oidc_map_is_read_every_30_s_and_a_failed_read_keeps_the_last(self):
        self.key()
        self.clock[0] += 20
        self.key()
        self.assertEqual(len(self.reads), 1)
        self.clock[0] += 15
        self.map_text = None  # the store fails: the last good map is kept
        self.assertEqual(self.key()[0], "sk-billing")
        self.assertEqual(len(self.reads), 2)
        self.clock[0] += 31
        self.map_text = json.dumps({**MAP, "oidc|acme|svc-1": {**MAP["oidc|acme|svc-1"], "stopped": True}})
        with self.assertRaises(ValueError):
            self.key()  # stopped in the map: refused within 30 s

    def test_a_google_token_still_takes_the_google_path(self):
        from onedoorai.litellm.identity import Identities

        google = "eyJhbGciOiJSUzI1NiJ9." + "eyJpc3MiOiJodHRwczovL2FjY291bnRzLmdvb2dsZS5jb20ifQ" + ".sig"
        with mock.patch.object(Identities, "_google_key", lambda self, t: ("sk-google", {"agent": "triage"})) as g:
            self.assertEqual(self.ids.key_for(google)[0], "sk-google")
        del g

    def test_the_agent_path_never_reads_team_members(self):
        import onedoorai.litellm.identity as identity

        src = open(identity.__file__, encoding="utf-8").read()
        for forbidden in ("members", "keydesk", "member_for"):
            self.assertNotIn(forbidden, src.replace("never reads team members", ""))


class MapFromKeyStoreTest(unittest.TestCase):
    def test_the_vm_reads_the_map_from_the_files_key_store(self):
        from onedoorai.adapters.key_store.files import Files
        from onedoorai.litellm.identity import Identities

        with tempfile.TemporaryDirectory() as d:
            Files(root=d).write("platform", json.dumps(MAP), "agents")
            with mock.patch.dict(os.environ, {"KEY_STORE": "files", "KEY_STORE_DIR": d}):
                ids = Identities(None, "platform/agents")
                self.assertEqual(ids.agents(30)["oidc|acme|svc-1"]["key"], "sk-billing")

    def test_agents_are_off_without_issuers_or_an_audience(self):
        import onedoorai.litellm.identity as identity

        with tempfile.TemporaryDirectory() as d:
            empty = os.path.join(d, "agent-issuers.json")
            open(empty, "w").write("[]")
            for env in ({"AGENTS_SECRET": "platform/agents"},
                        {"AGENTS_SECRET": "platform/agents", "AGENT_ISSUERS_FILE": empty},
                        {"AGENTS_SECRET": "platform/agents", "AGENT_ISSUERS_FILE": os.path.join(d, "missing.json")}):
                with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(identity, "_identities", None):
                    self.assertIsNone(identity.identities(), env)


class AgentKeysTest(unittest.TestCase):
    def run_keys(self, admin, w, stored):
        out = io.StringIO()
        keys.run(w, admin, apply=True, agents_secret="platform/agents", say=lambda s, flush=False: out.write(s + "\n"),
                 read=lambda p, s: stored.get(f"{p}/{s}"), write=lambda p, v, s="": stored.__setitem__(f"{p}/{s}", v) or "3")
        return out.getvalue()

    def test_an_oidc_agents_key_has_its_own_models_only(self):
        made = []

        class A(FakeAdmin):
            def teams(self):
                return {"orders": {"team_id": "id-orders", "models": ["orders-chat", "orders-code", "orders-big"]}}

            def create_agent(self, team_id, alias, models, days, agent, value=None):
                made.append((alias, models))
                return "sk-agent-" + agent["name"]
        w = wanted(orders=([], None))
        w["orders"]["models"] = ["orders-chat", "orders-code", "orders-big"]
        w["orders"]["agents"] = [{"name": "billing", "identity": "oidc|acme|svc-1", "models": ["orders-code"]},
                                 {"name": "triage", "identity": GOOGLE_EMAIL}]
        stored = {}
        out = self.run_keys(A({}), w, stored)
        self.assertEqual(sorted(made), [("orders~billing", ["orders-code"]), ("orders~triage", ["orders-chat", "orders-code", "orders-big"])])
        self.assertEqual(set(json.loads(stored["platform/agents"])), {"oidc|acme|svc-1", GOOGLE_EMAIL})
        self.assertNotIn("sk-agent", out)

    def test_keys_follow_team_never_widens_an_agents_list(self):
        w = {"models": ["orders-chat", "orders-code", "orders-new"], "follow": True}
        key = {"models": ["orders-code"]}
        agent = {"name": "billing", "models": ["orders-code"]}
        self.assertIsNone(keys.key_models(key, keys.agent_wanted(w, agent)))  # nothing added
        self.assertEqual(keys.key_models(key, keys.agent_wanted(w, {"name": "triage"}))[0],
                         ["orders-code", "orders-chat", "orders-new"])  # a Google agent: the team's, as in 1.1.5

    def test_stop_in_the_team_file_is_written_to_the_map(self):
        a = FakeAdmin({"orders": {"orders~billing": {"token": "t-b"}}})
        w = wanted(orders=([], None))
        w["orders"]["agents"] = [{"name": "billing", "identity": "oidc|acme|svc-1", "models": ["orders-chat"], "stopped": True}]
        stored = {"platform/agents": json.dumps({"oidc|acme|svc-1": {"key": "k", "team": "orders", "agent": "billing"}})}
        self.run_keys(a, w, stored)
        self.assertEqual(a.blocked, [("t-b", True)])
        self.assertTrue(json.loads(stored["platform/agents"])["oidc|acme|svc-1"]["stopped"])


class StopCommandTest(unittest.TestCase):
    def test_stop_blocks_the_agents_key_at_once(self):
        from onedoorai import agents

        a = FakeAdmin({"orders": {"orders~billing": {"token": "t-b"}}})
        out = io.StringIO()
        self.assertEqual(agents.run(a, "orders", "billing", True, say=lambda s, flush=False: out.write(s)), 0)
        self.assertEqual(a.blocked, [("t-b", True)])
        self.assertIn('"event": "agent.stopped"', out.getvalue())
        self.assertNotIn("t-b", out.getvalue())
        self.assertEqual(agents.run(a, "orders", "nobody", True, say=lambda s, flush=False: None), 2)


if __name__ == "__main__":
    unittest.main()
