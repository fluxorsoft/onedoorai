"""The key store adapters (since 1.1.5): secret-manager (the key step's own Secret Manager code, behind the interface) and
files (the open edition). No cloud call: Secret Manager is a pretend urlopen, as in test_keys.py."""
import base64
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from onedoorai import keys  # noqa: E402
from onedoorai.adapters.key_store.files import Files  # noqa: E402
from onedoorai.adapters.key_store.secret_manager import SecretManager  # noqa: E402
from onedoorai.core import adapters as core  # noqa: E402
from onedoorai.gate import keys as gate_keys  # noqa: E402


class FilesKeyStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.store = core.load("key_store", "files", root=str(self.dir / "keys"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_it_meets_the_interface_and_is_named(self):
        self.assertIsInstance(self.store, core.KeyStore)
        self.assertEqual(self.store.name, "files")
        self.assertIsNone(self.store.cloud)

    def test_each_write_is_a_new_version_and_read_gives_the_newest(self):
        self.assertIsNone(self.store.read("orders", "llm-gateway-key"))
        self.assertEqual(self.store.write("orders", "sk-one"), "1")
        self.assertEqual(self.store.write("orders", "sk-two"), "2")
        self.assertEqual(self.store.read("orders", "llm-gateway-key"), "sk-two")
        self.assertEqual(self.store.write("orders", "sk-ann", "llm-key-ann"), "1")
        self.assertEqual(self.store.read("orders", "llm-key-ann"), "sk-ann")
        self.assertEqual((self.dir / "keys" / "orders" / "llm-gateway-key" / "1").read_bytes(), b"sk-one")

    def test_retire_removes_only_the_deleted_keys_values(self):
        self.store.write("orders", "sk-old")
        self.store.write("orders", "sk-new")
        done = self.store.retire("orders", "llm-gateway-key", {hashlib.sha256(b"sk-old").hexdigest()})
        self.assertEqual(done, ["1"])
        self.assertFalse((self.dir / "keys" / "orders" / "llm-gateway-key" / "1").exists())
        self.assertEqual(self.store.read("orders", "llm-gateway-key"), "sk-new")
        self.assertEqual(self.store.retire("orders", "nothing-here", {"x"}), [])
        self.assertEqual(self.store.write("orders", "sk-third"), "3")  # numbers are never reused while a newer one is there

    def test_names_outside_the_folder_are_refused(self):
        for where, secret in (("..", "s"), ("orders", "../x"), ("a/b", "s"), ("orders", ""), ("orders", "s s")):
            with self.subTest((where, secret)):
                with self.assertRaises(ValueError):
                    self.store.write(where, "v", secret)
                with self.assertRaises(ValueError):
                    self.store.read(where, secret)
        self.assertEqual(list(self.dir.rglob("v")), [])

    @unittest.skipIf(os.name == "nt", "file modes are POSIX")
    def test_folders_are_0700_and_values_0600(self):
        self.store.write("orders", "sk-one")
        base = self.dir / "keys"
        for p in (base, base / "orders", base / "orders" / "llm-gateway-key"):
            self.assertEqual(p.stat().st_mode & 0o777, 0o700, p)
        self.assertEqual((base / "orders" / "llm-gateway-key" / "1").stat().st_mode & 0o777, 0o600)

    def test_the_folder_is_needed(self):
        with mock.patch.dict(os.environ, {"KEY_STORE_DIR": ""}):
            with self.assertRaisesRegex(ValueError, "KEY_STORE_DIR"):
                Files()
        with mock.patch.dict(os.environ, {"KEY_STORE_DIR": str(self.dir / "env")}):
            self.assertEqual(Files().root, self.dir / "env")


class SecretManagerKeyStoreTest(unittest.TestCase):
    """The adapter calls the key step's own functions: the same URLs, the same answers as before 1.1.5."""

    def setUp(self):
        self.calls, self.values = [], {"1": "sk-old", "2": "sk-new"}

        def fake_urlopen(r, timeout=None):
            u = r.full_url
            self.calls.append((u, r.get_header("Authorization"), r.data))
            if u.endswith(":addVersion"):
                body = {"name": "projects/p/secrets/s/versions/7"}
            elif u.endswith("?filter=state:ENABLED"):
                body = {"versions": [{"name": f"projects/p/secrets/s/versions/{v}"} for v in self.values]}
            elif u.endswith("versions/latest:access"):
                body = {"payload": {"data": base64.b64encode(b"sk-latest").decode()}}
            elif u.endswith(":access"):
                body = {"payload": {"data": base64.b64encode(self.values[u.split("/")[-1].split(":")[0]].encode()).decode()}}
            else:
                body = {}
            return io.BytesIO(json.dumps(body).encode())

        self.patch = mock.patch.object(keys.urllib.request, "urlopen", fake_urlopen)
        self.patch.start()
        self.store = core.load("key_store", "secret-manager", token=lambda: "pretend-token")

    def tearDown(self):
        self.patch.stop()

    def test_it_is_the_default_and_meets_the_interface(self):
        self.assertEqual(core.DEFAULTS["key_store"], "secret-manager")
        self.assertIsInstance(self.store, core.KeyStore)
        self.assertEqual(self.store.cloud, "gcp")

    def test_write_read_and_retire_are_the_key_steps_calls(self):
        self.assertEqual(self.store.write("orders-project", "sk-made", "llm-key-ann"), "7")
        url, auth, data = self.calls[-1]
        self.assertEqual(url, "https://secretmanager.googleapis.com/v1/projects/orders-project/secrets/llm-key-ann:addVersion")
        self.assertEqual(auth, "Bearer pretend-token")
        self.assertEqual(json.loads(data)["payload"]["data"], base64.b64encode(b"sk-made").decode())
        self.assertEqual(self.store.read("p", "s"), "sk-latest")
        self.assertEqual(self.store.retire("p", "s", {hashlib.sha256(b"sk-old").hexdigest()}), ["1"])
        self.assertEqual([c[0] for c in self.calls if c[0].endswith(":disable")],
                         ["https://secretmanager.googleapis.com/v1/projects/p/secrets/s/versions/1:disable"])


class KeyStepChoosesTheStoreTest(unittest.TestCase):
    def test_secret_manager_calls_run_as_before_and_files_passes_the_stores_methods(self):
        seen = []

        def fake_run(wanted, admin, **kw):
            seen.append(kw)
            return 0

        d = Path(tempfile.mkdtemp())
        try:
            (d / "w.json").write_text("{}")
            env = {"LITELLM_MASTER_KEY": "sk-admin", "KEY_STORE_DIR": str(d / "keys"), "KEY_STORE": ""}
            with mock.patch.object(keys, "run", fake_run), mock.patch.dict(os.environ, env):
                self.assertEqual(keys.main(["--wanted", str(d / "w.json")]), 0)
                self.assertEqual(keys.main(["--wanted", str(d / "w.json"), "--key-store", "files", "--apply"]), 0)
            self.assertNotIn("write", seen[0])  # the module's own functions, exactly as in 1.1.4
            self.assertEqual(seen[1]["write"].__self__.name, "files")
            self.assertEqual(seen[1]["read"].__self__.root, d / "keys")
            self.assertTrue(seen[1]["apply"])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_the_key_step_writes_to_the_files_store(self):
        from test_keys import FakeAdmin, wanted

        d = Path(tempfile.mkdtemp())
        try:
            store = Files(root=str(d))
            out = io.StringIO()
            changes = keys.run(wanted(orders=([1], None)), FakeAdmin({"orders": {}}), write=store.write, read=store.read,
                               retire=store.retire, apply=True, say=lambda s, flush=False: out.write(s + "\n"))
            self.assertEqual(changes, 1)
            self.assertEqual(store.read("orders-project", "llm-gateway-key"), "sk-made-by-litellm")
            self.assertNotIn("sk-made-by-litellm", out.getvalue())
        finally:
            shutil.rmtree(d, ignore_errors=True)


class GateReadsTheKeyStoreTest(unittest.TestCase):
    def test_eval_keys_come_from_the_store_and_a_missing_one_names_the_secret_never_a_value(self):
        d = Path(tempfile.mkdtemp())
        try:
            store = Files(root=str(d))
            store.write("evals-project", "sk-cand\n", "llm-eval-key-candidate")
            store.write("evals-project", "sk-judge", "llm-eval-key-judge")
            self.assertEqual(gate_keys.from_key_store(store, "evals-project", roles=["candidate", "judge"]),
                             {"candidate": "sk-cand", "judge": "sk-judge"})
            with self.assertRaisesRegex(RuntimeError, "llm-eval-key-retest: not stored"):
                gate_keys.from_key_store(store, "evals-project", roles=["retest"])

            class Broken:
                def read(self, where, secret):
                    raise PermissionError("sk-secret-value")

            with self.assertRaises(RuntimeError) as e:
                gate_keys.from_key_store(Broken(), "evals-project", roles=["judge"])
            self.assertNotIn("sk-secret-value", str(e.exception))
            self.assertIn("PermissionError", str(e.exception))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_a_vm_eval_team_without_a_project_reads_its_keys_where_the_key_step_wrote_them(self):
        # live test, 1.1.5: a cloud: vm team names no project; core/settings uses the team's name, and so must the gate
        from onedoorai.gate.plan import Settings

        cat = {"evals": {"team": "evals", "judge": "judge"}}
        self.assertEqual(Settings(cat, {"evals": {"cloud": "vm"}}).eval_team_project, "evals")
        self.assertEqual(Settings(cat, {"evals": {"project": "evals-project-id"}}).eval_team_project, "evals-project-id")


if __name__ == "__main__":
    unittest.main()


class TeamsFromTheSettingsTest(unittest.TestCase):
    """onedoorai keys --teams (the open edition): teams made and updated as the settings say; others left alone."""

    WANTED = {"orders": {"models": ["orders-local"], "max_budget": 10, "budget_duration": "monthly", "rpm_limit": 60,
                         "tpm_limit": 100000, "metadata": {"owner": "orders-leads@example.com"}, "team_member_budget": None,
                         "model_aliases": None},
              "support": {"models": ["support-chat", "support-local"], "max_budget": 20, "budget_duration": "monthly",
                          "rpm_limit": 60, "tpm_limit": 200000, "metadata": {"owner": "support-leads@example.com"},
                          "team_member_budget": None, "model_aliases": None}}

    class Admin:
        def __init__(self, teams):
            self.have, self.calls = teams, []

        def teams(self):
            return self.have

        def call(self, method, path, body=None):
            self.calls.append((method, path, body))
            return {}

    def run_sync(self, have, apply):
        out = io.StringIO()
        a = self.Admin(have)
        n = keys.sync_teams(self.WANTED, a, apply=apply, say=lambda s, flush=False: out.write(s + "\n"))
        return n, a.calls, [json.loads(x) for x in out.getvalue().splitlines()]

    def test_missing_teams_are_made_changed_ones_updated_others_left(self):
        have = {"support": {"team_id": "id-s", "models": ["support-local", "support-chat"], "max_budget": 20,
                            "budget_duration": "monthly", "rpm_limit": 30, "tpm_limit": 200000,
                            "metadata": {"owner": "support-leads@example.com"}},
                "old": {"team_id": "id-o"}}
        n, calls, lines = self.run_sync(have, apply=True)
        self.assertEqual(n, 2)
        self.assertEqual(calls[0], ("POST", "/team/new", {"team_alias": "orders", **{k: v for k, v in self.WANTED["orders"].items() if v is not None}}))
        self.assertEqual(calls[1][1], "/team/update")
        self.assertEqual(calls[1][2]["team_id"], "id-s")
        self.assertEqual([(x["team"], x["action"]) for x in lines], [("orders", "create"), ("support", "update"),
                                                                    ("old", "not in the settings: left as it is")])
        self.assertEqual(lines[1]["fields"], ["rpm_limit"])

    def test_without_apply_nothing_is_called_and_the_same_teams_keep(self):
        n, calls, lines = self.run_sync({}, apply=False)
        self.assertEqual((n, calls), (2, []))
        self.assertEqual({x["action"] for x in lines}, {"would create"})
        same = {t: {"team_id": "id-" + t, **{k: v for k, v in w.items() if v is not None}} for t, w in self.WANTED.items()}
        n, calls, lines = self.run_sync(same, apply=True)
        self.assertEqual((n, calls), (0, []))
