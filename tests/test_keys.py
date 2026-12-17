"""The key step, without LiteLLM or Google Cloud: python -m unittest discover -s tests"""
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from onedoorai import keys  # noqa: E402


class FakeAdmin:
    def __init__(self, existing):
        self.existing = existing  # {team: {alias: {...}}}
        self.created, self.deleted = [], []

    def teams(self):
        return {t: {"team_id": "id-" + t, "models": [t + "-chat"]} for t in ("orders", "support")}

    def keys(self, team_id):
        return dict(self.existing.get(team_id[3:], {}))

    def create(self, team_id, alias, models, days, value=None, user_id=None, daily_usd=None, aliases=None):
        self.created.append((alias, models, days, value) if user_id is None else (alias, user_id, daily_usd))
        self.aliases = getattr(self, "aliases", {}) | ({alias: aliases} if aliases else {})
        return value or "sk-made-by-litellm"

    def create_agent(self, team_id, alias, models, days, agent, value=None):
        self.created.append((alias, agent["identity"], agent.get("daily_usd")))
        return "sk-agent-" + agent["name"]

    def servers(self):
        return {"files": "id-files"}

    def set_team_servers(self, team_id, permission):
        self.team_servers = getattr(self, "team_servers", []) + [(team_id, permission)]

    def set_key_permission(self, token, permission):
        self.key_permissions = getattr(self, "key_permissions", []) + [(token, permission)]

    def block(self, token, blocked=True):
        self.blocked = getattr(self, "blocked", []) + [(token, blocked)]

    def ensure_member(self, team_id, user_id):
        self.members = getattr(self, "members", []) + [(team_id, user_id)]

    def delete(self, alias):
        self.deleted.append(alias)

    def set_key_aliases(self, token, aliases):
        self.updated_aliases = getattr(self, "updated_aliases", []) + [(token, aliases)]


def wanted(**teams):
    return {t: {"keys": k, "days": 30, "project": t + "-project", **({"maker": m} if m else {})} for t, (k, m) in teams.items()}


class KeysTest(unittest.TestCase):
    def run_keys(self, admin, w, apply=True, write=None):
        out, written = io.StringIO(), []
        write = write or (lambda project, value, secret="llm-gateway-key": written.append((project, value) if secret == "llm-gateway-key" else (project, secret)) or "7")
        changes = keys.run(w, admin, write=write, apply=apply, say=lambda s, flush=False: out.write(s + "\n"))
        return changes, [json.loads(x) for x in out.getvalue().splitlines()], written

    def test_existing_keys_are_adopted_and_nothing_is_written(self):
        a = FakeAdmin({"orders": {"orders-2": {"expires": "x"}}, "support": {"support-1": {}}})
        changes, lines, written = self.run_keys(a, wanted(orders=([2], None), support=([1], None)))
        self.assertEqual(changes, 0)
        self.assertEqual({l["action"] for l in lines}, {"keep"})
        self.assertEqual((a.created, a.deleted, written), ([], [], []))

    def test_a_new_key_is_made_by_litellm_and_written_to_the_team_secret_only(self):
        a = FakeAdmin({"orders": {"orders-2": {}}})
        changes, lines, written = self.run_keys(a, wanted(orders=([2, 3], None)))
        self.assertEqual(a.created, [("orders-3", ["orders-chat"], 30, None)])
        self.assertEqual(written, [("orders-project", "sk-made-by-litellm")])
        self.assertNotIn("sk-", json.dumps(lines))  # no value in the report

    def test_the_older_way_chooses_the_value(self):
        a = FakeAdmin({})
        self.run_keys(a, wanted(orders=([1], "terraform")))
        self.assertTrue(a.created[0][3].startswith("sk-") and len(a.created[0][3]) > 40)

    def test_a_key_no_longer_listed_is_deleted_and_others_are_never_touched(self):
        a = FakeAdmin({"orders": {"orders-1": {}, "orders-2": {}, "orders-ann": {}, "support-1": {}, "someone": {}}})
        changes, lines, _ = self.run_keys(a, wanted(orders=([2], None)))
        self.assertEqual(a.deleted, ["orders-1"])

    def test_a_deleted_keys_value_is_disabled_in_its_secret(self):
        a = FakeAdmin({"orders": {"orders-2": {"token": "hash-2"}, "orders-3": {"token": "hash-3"}}})
        retired = []
        out = io.StringIO()
        keys.run(wanted(orders=([3], None)), a, write=lambda *x: "9", apply=True, say=lambda s, flush=False: out.write(s + "\n"),
                 retire=lambda project, secret, gone: retired.append((project, secret, gone)) or ["1"])
        self.assertEqual(a.deleted, ["orders-2"])
        self.assertEqual(retired, [("orders-project", "llm-gateway-key", {"hash-2"})])
        self.assertIn('"versions": ["1"]', out.getvalue())

    def test_retire_versions_disables_only_the_deleted_keys_values(self):
        import base64, hashlib
        values = {"1": "sk-old", "2": "sk-new"}
        calls = []

        def fake_urlopen(r, timeout=None):
            calls.append(r.full_url)
            u = r.full_url
            if u.endswith("?filter=state:ENABLED"):
                body = {"versions": [{"name": f"projects/p/secrets/s/versions/{v}"} for v in values]}
            elif u.endswith(":access"):
                body = {"payload": {"data": base64.b64encode(values[u.split("/")[-1].split(":")[0]].encode()).decode()}}
            else:
                body = {}
            return io.BytesIO(json.dumps(body).encode())
        real = keys.urllib.request.urlopen
        keys.urllib.request.urlopen = fake_urlopen
        try:
            done = keys.retire_versions("p", "s", {hashlib.sha256(b"sk-old").hexdigest()}, token=lambda: "t")
        finally:
            keys.urllib.request.urlopen = real
        self.assertEqual(done, ["1"])
        self.assertEqual([c for c in calls if c.endswith(":disable")], ["https://secretmanager.googleapis.com/v1/projects/p/secrets/s/versions/1:disable"])

    def test_a_persons_key_carries_the_tools_names(self):
        names = {"gemini-3.8-flash": "orders-backup"}
        w = wanted(orders=([1], None))
        w["orders"].update(members=[{"id": "ann@example.com", "handle": "ann"}, {"id": "bob@example.com", "handle": "bob"}], aliases=names)
        a = FakeAdmin({"orders": {"orders-1": {}, "orders.bob": {"token": "t-bob", "aliases": {}}}})
        _, lines, _ = self.run_keys(a, w)
        self.assertEqual(a.aliases, {"orders.ann": names})          # a new key gets them
        self.assertEqual(a.updated_aliases, [("t-bob", names)])     # a key made before gets them too
        self.assertFalse(hasattr(a, "updated_aliases") and any(t == "orders-1" for t, _ in a.updated_aliases))  # not the team's key
        a2 = FakeAdmin({"orders": {"orders-1": {}, "orders.ann": {"token": "t", "aliases": names}, "orders.bob": {"token": "t2", "aliases": names}}})
        self.run_keys(a2, w)
        self.assertFalse(hasattr(a2, "updated_aliases"))           # nothing when they already match

    def test_without_apply_nothing_changes_and_the_difference_is_counted(self):
        a = FakeAdmin({"orders": {"orders-1": {}}})
        changes, lines, written = self.run_keys(a, wanted(orders=([2], None)), apply=False)
        self.assertEqual(changes, 2)
        self.assertEqual((a.created, a.deleted, written), ([], [], []))
        self.assertEqual(sorted(l["action"] for l in lines), ["would create", "would delete"])

    def test_if_the_secret_cannot_be_written_the_key_is_deleted(self):
        a = FakeAdmin({})

        def broken(project, value):
            raise OSError("denied")
        _, lines, _ = self.run_keys(a, wanted(orders=([1], None)), write=broken)
        self.assertEqual(a.deleted, ["orders-1"])
        self.assertIn("create failed", lines[0]["action"])


    def test_people_get_their_own_key_in_their_own_secret(self):
        a = FakeAdmin({"orders": {"orders-2": {}, "orders.gone": {}}})
        w = wanted(orders=([2], None))
        w["orders"]["members"] = [{"id": "ann.lee@example.com", "handle": "ann-lee", "daily_usd": 5}]
        _, lines, written = self.run_keys(a, w)
        self.assertEqual(a.created, [("orders.ann-lee", "ann.lee@example.com", 5)])
        self.assertEqual(a.members, [("id-orders", "ann.lee@example.com")])
        self.assertEqual(written, [("orders-project", "llm-key-ann-lee")])
        self.assertEqual(a.deleted, ["orders.gone"])  # no longer a member

    def test_agents_get_keys_a_map_and_a_stop_switch(self):
        a = FakeAdmin({"orders": {"orders~old": {"token": "t-old"}, "orders~paused": {"token": "t-p", "blocked": True},
                                  "orders~runaway": {"token": "t-r"}}})
        w = wanted(orders=([], None))
        w["orders"]["agents"] = [{"name": "sorter", "identity": "sorter@p.iam.gserviceaccount.com", "daily_usd": 2},
                                 {"name": "paused", "identity": "paused@p.iam.gserviceaccount.com"},
                                 {"name": "runaway", "identity": "runaway@p.iam.gserviceaccount.com", "stopped": True}]
        stored = {"gw/agents": json.dumps({"old@p.iam.gserviceaccount.com": {"key": "k", "team": "orders", "agent": "old"},
                                           "paused@p.iam.gserviceaccount.com": {"key": "kp", "team": "orders", "agent": "paused"},
                                           "runaway@p.iam.gserviceaccount.com": {"key": "kr", "team": "orders", "agent": "runaway"}})}
        out = io.StringIO()
        keys.run(w, a, apply=True, agents_secret="gw/agents", say=lambda s, flush=False: out.write(s + "\n"),
                 read=lambda p, s: stored.get(f"{p}/{s}"), write=lambda p, v, s="": stored.__setitem__(f"{p}/{s}", v) or "3")
        self.assertEqual(a.created, [("orders~sorter", "sorter@p.iam.gserviceaccount.com", 2)])
        self.assertEqual(a.deleted, ["orders~old"])
        self.assertEqual(sorted(a.blocked), [("t-p", False), ("t-r", True)])  # paused starts again, runaway stops
        self.assertEqual(json.loads(stored["gw/agents"])["sorter@p.iam.gserviceaccount.com"], {"key": "sk-agent-sorter", "team": "orders", "agent": "sorter", "calls_per_task": None})
        self.assertEqual(json.loads(stored["gw/agents"])["runaway@p.iam.gserviceaccount.com"]["stopped"], True)
        self.assertNotIn("old@p.iam.gserviceaccount.com", json.loads(stored["gw/agents"]))
        self.assertNotIn("sk-agent", out.getvalue())

    def test_an_agent_missing_from_a_lost_map_gets_a_new_key(self):
        a = FakeAdmin({"orders": {"orders~sorter": {"token": "t-s"}}})
        w = wanted(orders=([], None))
        w["orders"]["agents"] = [{"name": "sorter", "identity": "sorter@p.iam.gserviceaccount.com", "daily_usd": 2}]
        stored = {}  # the map secret is gone
        out = io.StringIO()
        keys.run(w, a, apply=True, agents_secret="gw/agents", say=lambda s, flush=False: out.write(s + "\n"),
                 read=lambda p, s: stored.get(f"{p}/{s}"), write=lambda p, v, s="": stored.__setitem__(f"{p}/{s}", v) or "3")
        self.assertEqual(a.deleted, ["orders~sorter"])
        self.assertEqual(a.created, [("orders~sorter", "sorter@p.iam.gserviceaccount.com", 2)])
        self.assertEqual(json.loads(stored["gw/agents"])["sorter@p.iam.gserviceaccount.com"]["key"], "sk-agent-sorter")
        self.assertIn('"action": "replace"', out.getvalue())
        self.assertNotIn("sk-agent", out.getvalue())

    def test_tool_servers_for_the_team_and_each_agent(self):
        a = FakeAdmin({"orders": {"orders~reader": {"token": "t-r", "object_permission": {"mcp_servers": []}}}})
        w = wanted(orders=([], None))
        w["orders"]["servers"] = {"files": ["read", "list"]}
        w["orders"]["agents"] = [{"name": "reader", "identity": "r@p.iam.gserviceaccount.com", "tools": {"files": ["read"]}}]
        self.run_keys(a, w)
        self.assertEqual(a.team_servers, [("id-orders", {"mcp_servers": ["files"], "mcp_tool_permissions": {"id-files": ["list", "read"]}})])
        self.assertEqual(a.key_permissions, [("t-r", {"mcp_servers": ["files"], "mcp_tool_permissions": {"id-files": ["read"]}})])

    def test_a_teams_own_key_gets_the_teams_tools(self):
        w = wanted(orders=([5], None))
        w["orders"]["servers"] = {"files": ["read"]}
        a = FakeAdmin({"orders": {"orders-5": {"token": "t5"}, "orders.ann": {"token": "ta"}}})
        _, lines, _ = self.run_keys(a, w)
        self.assertEqual(a.key_permissions, [("t5", {"mcp_servers": ["files"], "mcp_tool_permissions": {"id-files": ["read"]}})])
        self.assertIn("tools granted", json.dumps(lines))
        a2 = FakeAdmin({"orders": {"orders-5": {"token": "t5", "object_permission": {"mcp_servers": ["files"], "mcp_tool_permissions": {"id-files": ["read"]}}}}})
        self.run_keys(a2, w)
        self.assertFalse(hasattr(a2, "key_permissions"))   # nothing when it already matches

    def test_an_agent_without_tools_gets_none(self):
        from onedoorai.keys import permission
        self.assertEqual(permission({"files": ["*"]}, {"files": "x"}), {"mcp_servers": ["files"], "mcp_tool_permissions": {}})

    def test_the_probe_says_whether_chosen_values_are_still_accepted(self):
        class Refusing(FakeAdmin):
            def create(self, *a, **k):
                raise RuntimeError("POST /key/generate: 403 Custom API key values are disabled by your administrator")
        a = FakeAdmin({})
        self.assertTrue(keys.probe(a))
        self.assertEqual(len(a.deleted), 1)  # the probe key is removed
        self.assertFalse(keys.probe(Refusing({})))


class EvalAdmin(FakeAdmin):
    def teams(self):
        return {"evals": {"team_id": "id-evals", "models": ["evals-next", "evals-judge"]}}

    def create_eval(self, team_id, alias, models, days, budget_usd, value=None):
        self.created.append((alias, models, budget_usd))
        return "sk-eval-" + alias

    def update_eval(self, token, models, budget_usd):
        self.updated = getattr(self, "updated", []) + [(token, models, budget_usd)]


def eval_wanted(**extra):
    return {"evals": {"keys": [1], "days": 30, "project": "evals-project", "candidates": ["evals-next"],
                      "eval_keys": {"candidate": {"name": "evals_candidate", "models": ["evals-next"], "budget_usd": 20},
                                    "judge": {"name": "evals_judge", "models": ["evals-judge"], "budget_usd": 10}}, **extra}}


class EvalKeysTest(unittest.TestCase):
    """Eval keys as files (settings schema 3): made by this step, never by hand; candidates only on them."""
    run_keys = KeysTest.run_keys

    def test_eval_keys_are_made_with_their_models_and_budgets_in_their_own_secrets(self):
        a = EvalAdmin({})
        written = []
        changes, lines, _ = self.run_keys(a, eval_wanted(), write=lambda p, v, secret="llm-gateway-key": written.append((p, secret)) or "1")
        self.assertIn(("evals_candidate", ["evals-next"], 20), a.created)
        self.assertIn(("evals_judge", ["evals-judge"], 10), a.created)
        self.assertIn(("evals-1", ["evals-judge"], 30, None), a.created)  # the team's own key: never the candidate
        self.assertEqual(sorted(written), [("evals-project", "llm-eval-key-candidate"), ("evals-project", "llm-eval-key-judge"),
                                           ("evals-project", "llm-gateway-key")])
        self.assertNotIn("sk-", json.dumps(lines))

    def test_a_changed_candidate_list_updates_the_key_and_an_empty_one_deletes_it(self):
        have = {"evals_candidate": {"token": "t1", "models": ["evals-old"], "max_budget": 20.0},
                "evals_judge": {"token": "t2", "models": ["evals-judge"], "max_budget": 10.0}, "evals-1": {}}
        a = EvalAdmin({"evals": have})
        changes, lines, _ = self.run_keys(a, eval_wanted())
        self.assertEqual(a.updated, [("t1", ["evals-next"], 20)])
        self.assertEqual({l["alias"]: l["action"] for l in lines}["evals_judge"], "keep")
        w = eval_wanted(candidates=[])
        w["evals"]["eval_keys"]["candidate"]["models"] = []  # nothing to test now: no key that could call every model
        a = EvalAdmin({"evals": have})
        self.run_keys(a, w)
        self.assertEqual(a.deleted, ["evals_candidate"])

    def test_people_and_agents_never_get_candidates(self):
        a = EvalAdmin({})
        w = eval_wanted(members=[{"id": "ann@example.com", "handle": "ann"}])
        self.run_keys(a, w)
        self.assertIn(("evals.ann", "ann@example.com", None), a.created)
        self.assertEqual(keys.usual_models(["evals-next", "evals-judge"], w["evals"]), ["evals-judge"])
        with self.assertRaises(RuntimeError):  # never an empty list, which LiteLLM reads as every model
            keys.usual_models(["evals-next"], w["evals"])

    def test_the_retest_key_calls_approved_models_and_the_candidate_key_candidates_only(self):
        # founder, 2026-11-30: kept apart by the keys' own model lists in LiteLLM, not only by the gate
        a = EvalAdmin({})
        w = eval_wanted()
        w["evals"]["eval_keys"]["retest"] = {"name": "evals_retest", "models": ["evals-fast"], "budget_usd": 5}
        written = []
        self.run_keys(a, w, write=lambda p, v, secret="llm-gateway-key": written.append(secret) or "1")
        made = {c[0]: c[1] for c in a.created}
        self.assertEqual(made["evals_retest"], ["evals-fast"])
        self.assertEqual(made["evals_candidate"], ["evals-next"])
        self.assertIn("llm-eval-key-retest", written)

    def test_eval_key_names_mean_nothing_else(self):
        for name in ("evals_candidate", "evals_judge", "evals_redteam", "evals_retest"):
            self.assertTrue(keys.EVAL.match(name))
            self.assertFalse(keys.MANAGED.match(name) or keys.PERSON.match(name) or keys.AGENT.match(name))
        for name in ("evals-1", "evals.ann", "evals~bot", "evals_other", "evals+judge"):
            self.assertFalse(keys.EVAL.match(name))


class WithdrawnAdmin(FakeAdmin):
    def teams(self):
        return {"support": {"team_id": "id-support", "models": ["support-chat", "support-old"]}}

    def set_key_models(self, token, models, metadata):
        self.set_models = getattr(self, "set_models", []) + [(token, models, metadata)]


class WithdrawnModelsTest(unittest.TestCase):
    """Founder, 2026-11-30: past its deadline a model leaves the keys' model lists too, so a caller is refused by its key;
    it comes back when served again; no key ever gets an empty list (LiteLLM reads it as every model)."""
    run_keys = KeysTest.run_keys

    @staticmethod
    def wanted(withdrawn, models, **extra):
        return {"support": {"keys": [1], "days": 30, "project": "support-project", "models": models, "withdrawn": withdrawn,
                            **extra}}

    def test_a_withdrawn_model_leaves_team_person_and_agent_keys_and_comes_back(self):
        have = {"support-1": {"token": "t1", "models": ["support-chat", "support-old"]},
                "support.ann": {"token": "ta", "models": ["support-chat", "support-old"], "aliases": {}},
                "support~bot": {"token": "tb", "models": ["support-chat", "support-old"], "metadata": {"agent": "bot", "identity": "b@p.iam.gserviceaccount.com"}},
                "support-9": {"models": ["support-old"]}}  # not listed: deleted, never updated
        w = self.wanted(["support-chat"], ["support-old"], members=[{"id": "ann@example.com", "handle": "ann"}],
                        agents=[{"name": "bot", "identity": "b@p.iam.gserviceaccount.com"}])
        a = WithdrawnAdmin({"support": have})
        changes, lines, _ = self.run_keys(a, w)
        self.assertEqual(sorted(a.set_models), [
            ("t1", ["support-old"], {"withdrawn": ["support-chat"]}),
            ("ta", ["support-old"], {"withdrawn": ["support-chat"]}),
            ("tb", ["support-old"], {"agent": "bot", "identity": "b@p.iam.gserviceaccount.com", "withdrawn": ["support-chat"]})])
        self.assertEqual(a.deleted, ["support-9"])
        self.assertEqual(changes, 4)
        self.assertEqual({l["alias"]: l.get("withdrawn") for l in lines if "withdrawn" in l},
                         {"support-1": ["support-chat"], "support.ann": ["support-chat"], "support~bot": ["support-chat"]})
        # served again: given back, and the note goes
        back = {"support-1": {"token": "t1", "models": ["support-old"], "metadata": {"withdrawn": ["support-chat"]}}}
        a = WithdrawnAdmin({"support": back})
        self.run_keys(a, self.wanted([], ["support-chat", "support-old"]))
        self.assertEqual(a.set_models, [("t1", ["support-old", "support-chat"], {})])
        # nothing to do the second time
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-old", "support-chat"]}}})
        changes, _, _ = self.run_keys(a, self.wanted([], ["support-chat", "support-old"]))
        self.assertEqual((changes, hasattr(a, "set_models")), (0, False))

    def test_only_what_the_step_took_off_is_given_back(self):
        # a key made with fewer models than the team has keeps its own list: nothing is added that was not taken off
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-old"]}}})
        changes, _, _ = self.run_keys(a, self.wanted([], ["support-chat", "support-old"]))
        self.assertEqual((changes, hasattr(a, "set_models")), (0, False))

    def test_a_key_is_never_left_with_an_empty_list(self):
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-chat"]}}})
        changes, lines, _ = self.run_keys(a, self.wanted(["support-chat"], ["support-old"]))
        self.assertFalse(hasattr(a, "set_models"))  # left naming only a model that is not deployed
        self.assertIn("every model on this key is past its deadline", lines[0]["models"])
        # a key LiteLLM holds with an empty list (every model) is not one this step made: never touched
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": []}}})
        self.run_keys(a, self.wanted(["support-chat"], ["support-old"]))
        self.assertFalse(hasattr(a, "set_models"))

    def test_a_new_key_never_gets_a_withdrawn_model_nor_an_empty_list(self):
        a = WithdrawnAdmin({})
        self.run_keys(a, self.wanted(["support-chat"], ["support-old"]))
        self.assertEqual(a.created, [("support-1", ["support-old"], 30, None)])
        with self.assertRaises(RuntimeError):  # every model withdrawn: no key is made at all
            keys.usual_models(["support-chat"], {"withdrawn": ["support-chat"]})
        with self.assertRaises(RuntimeError):  # and none from an empty team list either
            keys.usual_models([], {})

    def test_without_an_evals_block_keys_are_never_changed(self):
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-chat", "support-old"]}}})
        w = self.wanted([], ["support-old"])
        del w["support"]["withdrawn"]
        changes, _, _ = self.run_keys(a, w)
        self.assertEqual((changes, hasattr(a, "set_models")), (0, False))

    def test_without_apply_the_change_is_counted_and_nothing_is_sent(self):
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-chat", "support-old"]}}})
        changes, lines, _ = self.run_keys(a, self.wanted(["support-chat"], ["support-old"]), apply=False)
        self.assertEqual((changes, hasattr(a, "set_models"), lines[0]["models_action"]), (1, False, "would update"))


class FollowTeamTest(unittest.TestCase):
    """Founder, 1 December 2026 (keys follow the team file, catalogue keys_follow_team, off by default): the key step keeps
    existing team, person and agent keys' model lists in step with the team file, with the withdrawn rules kept."""
    run_keys = KeysTest.run_keys

    @staticmethod
    def wanted(models, follow=True, **extra):
        return {"support": {"keys": [1], "days": 30, "project": "support-project", "models": models,
                            **({"follow": True} if follow else {}), **extra}}

    def test_an_approval_reaches_existing_team_person_and_agent_keys(self):
        have = {"support-1": {"token": "t1", "models": ["support-chat"]},
                "support.ann": {"token": "ta", "models": ["support-chat"], "aliases": {}},
                "support~bot": {"token": "tb", "models": ["support-chat"],
                                "metadata": {"agent": "bot", "identity": "b@p.iam.gserviceaccount.com"}}}
        w = self.wanted(["support-chat", "support-lite"], members=[{"id": "ann@example.com", "handle": "ann"}],
                        agents=[{"name": "bot", "identity": "b@p.iam.gserviceaccount.com"}])
        a = WithdrawnAdmin({"support": have})
        changes, lines, _ = self.run_keys(a, w)
        self.assertEqual(sorted(a.set_models), [
            ("t1", ["support-chat", "support-lite"], {}),
            ("ta", ["support-chat", "support-lite"], {}),
            ("tb", ["support-chat", "support-lite"], {"agent": "bot", "identity": "b@p.iam.gserviceaccount.com"})])
        self.assertEqual(changes, 3)
        self.assertEqual({l["alias"]: (l["added"], l["taken_away"]) for l in lines},
                         {a_: (["support-lite"], []) for a_ in ("support-1", "support.ann", "support~bot")})
        # in step: nothing to do the second time
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-chat", "support-lite"]}}})
        changes, _, _ = self.run_keys(a, self.wanted(["support-chat", "support-lite"]))
        self.assertEqual((changes, hasattr(a, "set_models")), (0, False))

    def test_a_model_taken_away_leaves_the_keys(self):
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-chat", "support-old"]}}})
        changes, lines, _ = self.run_keys(a, self.wanted(["support-chat"]))
        self.assertEqual(a.set_models, [("t1", ["support-chat"], {})])
        self.assertEqual((changes, lines[0]["taken_away"], lines[0]["added"]), (1, ["support-old"], []))

    def test_candidates_never_reach_team_person_or_agent_keys(self):
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-chat"]}}})
        changes, _, _ = self.run_keys(a, self.wanted(["support-chat", "support-next"], candidates=["support-next"]))
        self.assertEqual((changes, hasattr(a, "set_models")), (0, False))

    def test_withdrawn_models_stay_off_and_come_back_when_served(self):
        # past its deadline: off, noted in the metadata, while a newly given model is added
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-chat", "support-old"]}}})
        _, lines, _ = self.run_keys(a, self.wanted(["support-old", "support-lite"], withdrawn=["support-chat"]))
        self.assertEqual(a.set_models, [("t1", ["support-old", "support-lite"], {"withdrawn": ["support-chat"]})])
        self.assertEqual((lines[0]["withdrawn"], lines[0]["added"], lines[0]["taken_away"]), (["support-chat"], ["support-lite"], []))
        # served again: given back, and the note goes
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-old", "support-lite"],
                                                      "metadata": {"withdrawn": ["support-chat"]}}}})
        _, lines, _ = self.run_keys(a, self.wanted(["support-chat", "support-old", "support-lite"], withdrawn=[]))
        self.assertEqual(a.set_models, [("t1", ["support-old", "support-lite", "support-chat"], {})])
        self.assertEqual((lines[0]["restored"], lines[0]["added"]), (["support-chat"], []))

    def test_never_an_empty_list(self):
        # every model withdrawn, or none left in the team file for keys: the key is left as it is
        for w in (self.wanted([], withdrawn=["support-chat"]), self.wanted(["support-next"], candidates=["support-next"])):
            a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-chat"]}}})
            changes, lines, _ = self.run_keys(a, w)
            self.assertFalse(hasattr(a, "set_models"))
            self.assertIn("an empty list would call every model", lines[0]["models"])
        # a key LiteLLM holds with an empty list (every model) is not one this step made: never touched
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": []}}})
        self.run_keys(a, self.wanted(["support-chat"]))
        self.assertFalse(hasattr(a, "set_models"))

    def test_off_by_default_a_key_keeps_the_models_it_was_made_with(self):
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-chat"]}}})
        changes, lines, _ = self.run_keys(a, self.wanted(["support-chat", "support-lite"], follow=False, withdrawn=[]))
        self.assertEqual((changes, hasattr(a, "set_models"), "added" in lines[0]), (0, False, False))

    def test_eval_keys_and_keys_made_by_hand_are_not_touched(self):
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-chat", "support-lite"]},
                                        "support_retest": {"token": "te", "models": ["support-chat"]},
                                        "my-own-key": {"token": "th", "models": ["support-chat"]}}})
        w = self.wanted(["support-chat", "support-lite"],
                        eval_keys={"retest": {"name": "support_retest", "models": ["support-chat"]}})
        changes, _, _ = self.run_keys(a, w)
        self.assertEqual((changes, hasattr(a, "set_models"), a.deleted), (0, False, []))

    def test_without_apply_the_change_is_counted_and_nothing_is_sent(self):
        a = WithdrawnAdmin({"support": {"support-1": {"token": "t1", "models": ["support-chat"]}}})
        changes, lines, _ = self.run_keys(a, self.wanted(["support-chat", "support-lite"]), apply=False)
        self.assertEqual((changes, hasattr(a, "set_models"), lines[0]["models_action"]), (1, False, "would update"))


class HandleTest(unittest.TestCase):
    def test_the_helper_and_the_settings_agree(self):
        from onedoorai.key import handle
        self.assertEqual(handle("Ann.Lee@example.com"), "ann-lee")
        self.assertEqual(handle("x__y+z@example.com"), "x-y-z")


if __name__ == "__main__":
    unittest.main()
