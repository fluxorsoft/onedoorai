"""The adapter registry, the rules the core enforces, and each Google Cloud adapter's conformance with pretend services.

No cloud call: every adapter gets a pretend HTTP service and a pretend token. The identity tests need google-auth and
cryptography (as in the gateway image) and are skipped without them.
"""
import asyncio
import io
import json
import os
import re
import shutil
import tempfile
import sys
import threading
import tomllib
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from onedoorai.adapters import _google  # noqa: E402
from onedoorai.adapters.cost_sink.bigquery import BigQuery  # noqa: E402
from onedoorai.adapters.cost_sink.postgres import Postgres  # noqa: E402
from onedoorai.adapters.evidence_store.files import Files  # noqa: E402
from onedoorai.adapters.evidence_store.gcs import CloudStorage  # noqa: E402
from onedoorai.adapters.guardrail.model_armor import ModelArmor  # noqa: E402
from onedoorai.adapters.model_provider.vertex import Vertex  # noqa: E402
from onedoorai.core import adapters as core  # noqa: E402

try:
    import cryptography  # noqa: F401
    import google.auth  # noqa: F401
except ImportError:
    google = None


def token():
    return "pretend-token"


# ---- pretend services -----------------------------------------------------------------------------------------------
class PretendStorage:
    """Cloud Storage's JSON API, as far as the evidence store uses it: create-only uploads, list, read."""

    def __init__(self):
        self.objects, self.calls = {}, []

    def __call__(self, method, url, body=None, headers=None, **kw):
        from urllib.parse import parse_qs, unquote, urlparse

        self.calls.append((method, url, (headers or {}).get("Authorization")))
        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if method == "POST" and u.path.startswith("/upload/storage/v1/b/"):
            name = q["name"]
            if q.get("ifGenerationMatch") == "0" and name in self.objects:
                raise _google.HttpError(412, b'{"error": "conditionNotMet"}')
            self.objects[name] = body
            return 200, json.dumps({"name": name}).encode()
        if method == "GET" and q.get("alt") == "media":
            name = unquote(u.path.split("/o/", 1)[1])
            if name not in self.objects:
                raise _google.HttpError(404)
            return 200, self.objects[name]
        if method == "GET" and u.path.endswith("/o"):
            items = [{"name": n} for n in sorted(self.objects) if n.startswith(q.get("prefix", ""))]
            return 200, json.dumps({"items": items}).encode()
        raise _google.HttpError(400)


class ArmorHandler(BaseHTTPRequestHandler):
    """Model Armor: answers by the words in the text, as gateways/litellm/gateway/tests/integration/fake_google.py."""
    seen = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)))
        prompt = self.path.endswith(":sanitizeUserPrompt")
        text = body["userPromptData" if prompt else "modelResponseData"]["text"]
        ArmorHandler.seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "prompt": prompt})
        if "FAILWORD" in text:
            return self.answer(500, {"error": "no"})
        if "SLOWWORD" in text:
            import time
            time.sleep(1.5)
        match = "MATCH_FOUND" if "BLOCKWORD" in text else "NO_MATCH_FOUND"
        ran = "EXECUTION_SKIPPED" if "SKIPWORD" in text else "EXECUTION_SUCCESS"
        sdp = "MATCH_FOUND" if "CARDWORD" in text else "NO_MATCH_FOUND"
        self.answer(200, {"sanitizationResult": {
            "filterMatchState": "MATCH_FOUND" if "MATCH_FOUND" in (match, sdp) else "NO_MATCH_FOUND",
            "invocationResult": "PARTIAL" if "PARTWORD" in text else "SUCCESS",
            "filterResults": {
                "pi_and_jailbreak": {"piAndJailbreakFilterResult": {"executionState": ran, "matchState": match}},
                "sdp": {"sdpFilterResult": {"inspectResult": {"executionState": "EXECUTION_SUCCESS", "matchState": sdp}}}}}})

    def answer(self, code, value):
        data = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def run(coro):
    return asyncio.run(coro)


# ---- the registry ---------------------------------------------------------------------------------------------------
class RegistryTest(unittest.TestCase):
    def test_pyproject_the_registry_and_the_settings_rules_name_the_same_adapters(self):
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["entry-points"]
        registered = {kind: dict(pyproject[group]) for kind, group in core.KINDS.items()}
        self.assertEqual(registered, core.BUILT_IN)
        tf = (ROOT / "core" / "settings" / "main.tf").read_text()
        block = re.search(r"installed_adapters = \{(.*?)\n  \}", tf, re.S).group(1)
        in_tf = {k: re.findall(r'"([^"]+)"', v) for k, v in re.findall(r"(\w+)\s*=\s*\[([^\]]*)\]", block)}
        self.assertEqual(in_tf, {k: sorted(v) for k, v in core.BUILT_IN.items()})
        defaults = dict(re.findall(r'(\w+) = "([^"]+)"', re.search(r"default_adapters = \{(.*?)\}", tf).group(1)))
        self.assertEqual(defaults, core.DEFAULTS)

    def test_each_adapter_loads_and_meets_its_kinds_interface(self):
        settings = {"evidence_store": {"bucket": "your-evidence-bucket", "http": PretendStorage(), "token": token},
                    "guardrail": {"project": "your-project-id", "location": "europe-west1", "template": "t", "token": token}}
        for kind, name in core.DEFAULTS.items():
            with self.subTest(kind):
                adapter = core.load(kind, name, **settings.get(kind, {}))
                self.assertIsInstance(adapter, core.PROTOCOLS[kind])
                self.assertEqual(adapter.name, name)

    def test_a_name_not_installed_or_a_wrong_kind_is_refused(self):
        with self.assertRaisesRegex(core.SettingsError, "no guardrail adapter 'content-safety' is installed"):
            core.load("guardrail", "content-safety")
        with self.assertRaisesRegex(core.SettingsError, "not a kind of adapter"):
            core.installed("vector_store")
        self.assertEqual(core.problems({"guardrail": "model-armor", "evidence_store": {"name": "gcs", "bucket": "b"}}), [])
        reasons = core.problems({"guardrail": "content-safety", "evidence_store": {"name": "tape-library"}, "vector_store": "x"})
        self.assertEqual(len(reasons), 3, reasons)
        self.assertEqual(core.chosen({"evidence_store": {"name": "gcs", "bucket": "b"}})["evidence_store"], ("gcs", {"bucket": "b"}))

    def test_a_class_that_does_not_meet_the_interface_is_refused(self):
        from importlib.metadata import EntryPoint

        core.BUILT_IN["guardrail"]["odd"] = "onedoorai.adapters.model_provider.vertex:Vertex"
        try:
            with self.assertRaisesRegex(core.SettingsError, "does not meet the guardrail interface"):
                core.load("guardrail", "odd")
        finally:
            del core.BUILT_IN["guardrail"]["odd"]
        self.assertTrue(EntryPoint)


# ---- fail closed (the core's job) -----------------------------------------------------------------------------------
class Pretend:
    name = "pretend"
    max_characters = 50

    def __init__(self, behaviour):
        self.behaviour = behaviour

    async def check(self, text, *, direction, team, rule_set=None):
        b = self.behaviour
        if b == "raise":
            raise ConnectionError("down")
        if b == "slow":
            await asyncio.sleep(5)
        if b == "odd":
            return {"allowed": True}
        if b == "incomplete":
            return core.Verdict(allowed=True, complete=False, detail="a filter was not run")
        if b == "match":
            return core.Verdict(allowed=False, complete=True, filters=("sdp",))
        return core.Verdict(allowed=True, complete=True)


class FailClosedTest(unittest.TestCase):
    def test_only_a_complete_check_that_allows_lets_a_call_through(self):
        self.assertTrue(run(core.guard(Pretend("ok"), "hello", direction="request", team="t")).allowed)
        for b in ("raise", "odd", "incomplete", "match"):
            with self.subTest(b):
                self.assertFalse(run(core.guard(Pretend(b), "hello", direction="request", team="t")).allowed)
        slow = run(core.guard(Pretend("slow"), "hello", direction="request", team="t", timeout=0.2))
        self.assertEqual((slow.allowed, slow.complete), (False, False))
        self.assertIn("no answer", slow.detail)

    def test_text_longer_than_the_adapter_checks_is_refused_before_the_check(self):
        v = run(core.guard(Pretend("ok"), "x" * 51, direction="request", team="t"))
        self.assertFalse(v.allowed)
        self.assertIn("at most 50", v.detail)

    def test_the_refusal_says_blocked_and_names_the_adapter_and_filters_not_the_words(self):
        v = run(core.guard(Pretend("match"), "my card 4111", direction="response", team="t"))
        msg = core.refusal("pretend", v)
        self.assertEqual(msg, "Content blocked by pretend (pretend: sdp)")
        self.assertNotIn("4111", msg)
        self.assertIn("the check failed", core.refusal("pretend", run(core.guard(Pretend("raise"), "x", direction="request", team="t"))))

    def test_the_adapter_is_named_once(self):
        # 1.1.3 said "Content blocked by model-armor (model-armor: model-armor: the check failed (HttpError))"
        msg = core.refusal("pretend", run(core.guard(Pretend("raise"), "x", direction="request", team="t")))
        self.assertEqual(msg, "Content blocked by pretend (pretend: the guardrail is unavailable: the check failed (ConnectionError))")
        self.assertEqual(msg.count("pretend:"), 1)
        own = core.Verdict(allowed=False, complete=False, detail="pretend: a filter was not run")  # an adapter's own words
        self.assertEqual(core.refusal("pretend", own), "Content blocked by pretend (pretend: a filter was not run)")

    def test_unavailable_is_told_apart_from_blocked(self):
        for b in ("raise", "odd"):
            v = run(core.guard(Pretend(b), "x", direction="request", team="t"))
            self.assertEqual((v.allowed, v.unavailable, core.refusal_status(v)), (False, True, 503))
            self.assertIn("blocked", core.refusal("pretend", v))  # still a refusal, in the words the contract promises
        slow = run(core.guard(Pretend("slow"), "x", direction="request", team="t", timeout=0.2))
        self.assertEqual((slow.unavailable, core.refusal_status(slow)), (True, 503))
        for b in ("match", "incomplete"):
            v = run(core.guard(Pretend(b), "x", direction="request", team="t"))
            self.assertEqual((v.unavailable, core.refusal_status(v)), (False, 400))
        long = run(core.guard(Pretend("ok"), "x" * 51, direction="request", team="t"))
        self.assertEqual((long.unavailable, core.refusal_status(long)), (False, 400))

    def test_a_cost_sink_never_fails_a_call(self):
        class Broken:
            name = "broken"

            def write(self, record):
                raise OSError("disk full")

        before = core.FAILED_WRITES["count"]
        self.assertFalse(core.write_cost(Broken(), {"ok": True}))
        self.assertEqual(core.FAILED_WRITES["count"], before + 1)


# ---- the Google Cloud adapters, each against a pretend service ------------------------------------------------------
class VertexTest(unittest.TestCase):
    catalogue = {"models": {"gemini-3.5-flash": {"locations": ["eu", "global"], "price": {"input": 0.3, "output": 2.5},
                                                  "context_length": 1048576, "timeout_seconds": 60},
                            "other": {"locations": ["eu"], "provider": "bedrock"}}}

    def test_rows_as_the_config_step_makes_them(self):
        v = Vertex(self.catalogue, {"orders": "orders-project-id"})
        rows = v.deployments("orders", "fast", "gemini-3.5-flash", ["eu", "global"])
        self.assertEqual([(r.model_name, r.order, r.litellm_params["vertex_location"]) for r in rows],
                         [("orders-fast", 1, "eu"), ("orders-fast", 2, "global")])
        self.assertEqual(rows[0].litellm_params["model"], "vertex_ai/gemini-3.5-flash")
        self.assertEqual(rows[0].litellm_params["vertex_project"], "orders-project-id")
        self.assertEqual(rows[0].model_info["max_input_tokens"], 1048576)
        self.assertEqual(v.price("gemini-3.5-flash", "eu"), (0.3e-6, 2.5e-6))
        self.assertIsNone(v.price("other", "eu"))  # no price in the catalogue: none guessed

    def test_what_it_cannot_serve_is_refused_with_reasons(self):
        v = Vertex(self.catalogue)
        self.assertEqual(v.check("gemini-3.5-flash", ["eu"]), [])
        self.assertIn("not offered in 'us'", v.check("gemini-3.5-flash", ["us"])[0])
        self.assertIn("not in the catalogue", v.check("nope", ["eu"])[0])
        self.assertIn("provider 'bedrock'", v.check("other", ["eu"])[0])


class ModelArmorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ArmorHandler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.armor = ModelArmor(project="your-project-id", location="europe-west1", template="t", templates={"red": "t-red"},
                               endpoint=f"http://127.0.0.1:{cls.server.server_address[1]}", token=token, max_characters=100)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def check(self, text, direction="request", team="orders"):
        return run(core.guard(self.armor, text, direction=direction, team=team, timeout=1.0))

    def test_a_clean_text_passes_and_the_right_template_and_identity_are_used(self):
        ArmorHandler.seen.clear()
        self.assertTrue(self.check("hello").allowed)
        self.assertTrue(self.check("an answer", direction="response", team="red").allowed)
        self.assertEqual(ArmorHandler.seen[0]["auth"], "Bearer pretend-token")
        self.assertTrue(ArmorHandler.seen[0]["path"].endswith("/projects/your-project-id/locations/europe-west1/templates/t:sanitizeUserPrompt"))
        self.assertTrue(ArmorHandler.seen[1]["path"].endswith("/templates/t-red:sanitizeModelResponse"))

    def test_a_match_refuses_and_names_the_filter(self):
        v = self.check("BLOCKWORD")
        self.assertEqual((v.allowed, v.complete, v.filters), (False, True, ("pi_and_jailbreak",)))
        self.assertEqual(self.check("CARDWORD", direction="response").filters, ("sdp",))
        self.assertEqual(core.refusal(self.armor.name, v), "Content blocked by model-armor (model-armor: pi_and_jailbreak)")

    def test_fail_closed_skipped_partial_error_slow_and_too_long_all_refuse(self):
        for text in ("SKIPWORD", "PARTWORD", "FAILWORD", "SLOWWORD", "x" * 101):
            with self.subTest(text[:9]):
                v = self.check(text)
                self.assertEqual((v.allowed, v.complete), (False, False), v)

    def test_an_unreachable_model_armor_refuses(self):
        gone = ModelArmor(project="p", location="l", template="t", endpoint="http://127.0.0.1:9", token=token)
        self.assertFalse(run(core.guard(gone, "hello", direction="request", team="t", timeout=2)).allowed)


class BigQueryTest(unittest.TestCase):
    def test_write_is_the_usage_records_line(self):
        out = io.StringIO()
        BigQuery(out=out).write({"team": "orders", "ok": False, "task": "a.b"})
        line = json.loads(out.getvalue())
        self.assertEqual(line, {"severity": "ERROR", "message": "llm usage", "llm_usage": {"team": "orders", "ok": False, "task": "a.b"}})

    def test_query_passes_filters_as_parameters_and_reads_rows(self):
        calls = []

        def http(method, url, body=None, headers=None, **kw):
            calls.append((method, url, body, headers))
            return 200, json.dumps({"jobComplete": True, "rows": [{"f": [{"v": json.dumps({"task": "e1.s1", "cost_usd": 0.1})}]}]}).encode()

        rows = list(BigQuery("your-project-id.llm_usage", http=http, token=token).query(team="evals", task_prefix="e1'; DROP"))
        self.assertEqual(rows, [{"task": "e1.s1", "cost_usd": 0.1}])
        method, url, body, headers = calls[0]
        self.assertEqual(url, "https://bigquery.googleapis.com/bigquery/v2/projects/your-project-id/queries")
        self.assertNotIn("DROP", body["query"])  # the words are a parameter, never pasted into the SQL
        self.assertEqual({p["name"]: p["parameterValue"]["value"] for p in body["queryParameters"]},
                         {"team": "evals", "task_prefix": "e1'; DROP", "since": None})
        self.assertEqual(headers["Authorization"], "Bearer pretend-token")


class MetadataTokenTest(unittest.TestCase):
    """The access token from the metadata server is kept until five minutes before it expires: one metadata call, not
    one a request (live test 1.1.5: the dashboard's 64 parallel evidence reads each asked for a token, and its first
    /runs over 1,000 runs timed out on Cloud Run)."""

    def setUp(self):
        self.calls = 0
        self.expires_in = 3599
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                test.calls += 1
                body = json.dumps({"access_token": f"t{test.calls}", "expires_in": test.expires_in}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.old = os.environ.get("GCE_METADATA_HOST")
        os.environ["GCE_METADATA_HOST"] = f"127.0.0.1:{self.server.server_address[1]}"
        _google._TOKEN.update(value=None, until=0.0)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        if self.old is None:
            os.environ.pop("GCE_METADATA_HOST", None)
        else:
            os.environ["GCE_METADATA_HOST"] = self.old
        _google._TOKEN.update(value=None, until=0.0)

    def test_many_threads_share_one_token(self):
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=64) as pool:
            tokens = set(pool.map(lambda _: _google.token(), range(500)))
        self.assertEqual(tokens, {"t1"})
        self.assertEqual(self.calls, 1)

    def test_a_token_near_its_expiry_is_asked_for_again(self):
        self.expires_in = 200  # under the five minutes kept back: never reused
        self.assertEqual(_google.token(), "t1")
        self.assertEqual(_google.token(), "t2")
        self.assertEqual(self.calls, 2)


class CloudStorageTest(unittest.TestCase):
    def setUp(self):
        self.gcs = PretendStorage()
        self.store = CloudStorage("your-evidence-bucket", http=self.gcs, token=token)

    def test_put_list_get(self):
        ref = self.store.put("evals-next", "20261215T100000Z-abc", {"evidence.json": b"{}", "a.eval": b"zip"})
        self.assertEqual(ref.uri, "gs://your-evidence-bucket/evidence/evals-next/20261215T100000Z-abc/")
        self.assertIn("ifGenerationMatch=0", self.gcs.calls[0][1])
        self.assertEqual([r.run_id for r in self.store.list("evals-next")], ["20261215T100000Z-abc"])
        self.assertEqual(self.store.get(ref.uri + "a.eval"), b"zip")

    def test_evidence_is_never_overwritten(self):
        self.store.put("a", "r1", {"evidence.json": b"first"})
        with self.assertRaises(core.EvidenceExists):
            self.store.put("a", "r1", {"evidence.json": b"second"})
        self.assertEqual(self.store.get("gs://your-evidence-bucket/evidence/a/r1/evidence.json"), b"first")

    def test_logs_are_written_locally_first(self):
        import os
        self.assertTrue(os.path.isdir(self.store.log_dir("a", "r1")))


@unittest.skipIf(google is None, "google-auth and cryptography are not installed")
class GoogleIdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import datetime

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec, rsa
        from cryptography.x509.oid import NameOID

        rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(rsa_key.public_key()).serial_number(1)
                .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1))
                .sign(rsa_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM).decode())
        ec_key = ec.generate_private_key(ec.SECP256R1())
        cls.rsa_pem = rsa_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        cls.ec_pem = ec_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        ec_public = ec_key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        from onedoorai.adapters.identity.google import IAP_KEYS, ID_CERTS, GoogleIdentity

        cls.identity = GoogleIdentity(fetch=lambda url: {ID_CERTS: {"k1": cert}, IAP_KEYS: {"e1": ec_public}}[url])

    def token(self, iap=False, **claims):
        import time

        from google.auth import crypt, jwt

        t = int(time.time())
        body = {"iss": "https://cloud.google.com/iap" if iap else "https://accounts.google.com", "aud": "https://door.example.com",
                "sub": "1234", "email": "ana@example.com", "iat": t, "exp": t + 600, **claims}
        signer = crypt.ES256Signer.from_string(self.ec_pem, "e1") if iap else crypt.RSASigner.from_string(self.rsa_pem, "k1")
        return jwt.encode(signer, body).decode()

    def test_an_id_token_and_an_iap_assertion_give_the_principal(self):
        p = self.identity.verify(self.token(), "https://door.example.com")
        self.assertEqual((p.subject, p.email, p.kind), ("1234", "ana@example.com", "person"))
        agent = self.identity.verify(self.token(email="sorter@team-project.iam.gserviceaccount.com"), "https://door.example.com")
        self.assertEqual(agent.kind, "agent")
        self.assertEqual(self.identity.verify(self.token(iap=True), "https://door.example.com").email, "ana@example.com")

    def test_everything_else_is_unauthenticated(self):
        bad = {"wrong audience": (self.token(aud="https://elsewhere.example.com"), "https://door.example.com"),
               "expired": (self.token(exp=1), "https://door.example.com"),
               "other issuer": (self.token(iss="https://evil.example.com"), "https://door.example.com"),
               "iap issuer on an id token": (self.token(iss="https://cloud.google.com/iap"), "https://door.example.com"),
               "unverified email": (self.token(email_verified=False), "https://door.example.com"),
               "tampered": (self.token()[:-6] + "AAAAAA", "https://door.example.com"),
               "not a token": ("hello", "https://door.example.com")}
        for name, (t, aud) in bad.items():
            with self.subTest(name):
                with self.assertRaises(core.Unauthenticated):
                    self.identity.verify(t, aud)


# ---- the open edition's adapters (since 1.1.4) ---------------------------------------------------------------------------
class FilesTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.store = Files(root=self.dir / "evidence")

    def tearDown(self):
        for p in self.dir.rglob("*"):
            try:
                p.chmod(0o644)
            except OSError:
                pass
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_put_list_get(self):
        ref = self.store.put("evals-next", "20261215T100000Z-abc", {"evidence.json": b"{}", "a.eval": b"zip",
                                                                     "summary/evidence/m/20261215T100000Z.json": b"{}"})
        self.assertTrue(ref.uri.startswith("file://") and ref.uri.endswith("/evals-next/20261215T100000Z-abc/"), ref.uri)
        self.assertEqual([(r.alias, r.run_id) for r in self.store.list()], [("evals-next", "20261215T100000Z-abc")])
        self.assertEqual([r.run_id for r in self.store.list("evals-next")], ["20261215T100000Z-abc"])
        self.assertEqual(self.store.get(ref.uri + "a.eval"), b"zip")
        self.assertEqual(self.store.get(self.store.uri("evals-next", "20261215T100000Z-abc", "summary/evidence/m/20261215T100000Z.json")), b"{}")
        self.assertEqual(list(self.store.list("nothing-here")), [])

    def test_evidence_is_never_overwritten(self):
        self.store.put("a", "r1", {"evidence.json": b"first"})
        with self.assertRaises(core.EvidenceExists):
            self.store.put("a", "r1", {"evidence.json": b"second"})
        self.assertEqual(self.store.get(self.store.uri("a", "r1", "evidence.json")), b"first")
        stored = self.dir / "evidence" / "a" / "r1" / "evidence.json"
        if os.name != "nt":
            self.assertEqual(stored.stat().st_mode & 0o777, 0o444)
        self.assertEqual([p.name for p in stored.parent.iterdir()], ["evidence.json"])  # no temporary file left

    def test_without_links_the_name_is_still_created_exclusively(self):
        real = os.link

        def no_links(*a, **k):
            raise PermissionError("no links here")

        os.link = no_links
        try:
            self.store.put("a", "r1", {"x.eval": b"one"})
            with self.assertRaises(core.EvidenceExists):
                self.store.put("a", "r1", {"x.eval": b"two"})
        finally:
            os.link = real
        self.assertEqual(self.store.get(self.store.uri("a", "r1", "x.eval")), b"one")

    def test_nothing_outside_the_folder_is_read_or_written(self):
        (self.dir / "secret.txt").write_text("no")
        for bad in ("../x", "a/b", "..", "", ".hidden"):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.store.put(bad, "r1", {"evidence.json": b"{}"})
        with self.assertRaises(ValueError):
            self.store.put("a", "r1", {"../../secret.txt": b"x"})
        with self.assertRaises(ValueError):
            self.store.get((self.dir / "secret.txt").as_uri())
        with self.assertRaises(ValueError):
            self.store.get("gs://your-evidence-bucket/evidence/a/r1/evidence.json")
        self.assertEqual((self.dir / "secret.txt").read_text(), "no")

    def test_logs_are_written_in_a_staging_folder_first(self):
        d = self.store.log_dir("a", "r1")
        self.assertTrue(os.path.isdir(d))
        self.assertFalse(Path(d).resolve().is_relative_to(self.store.root))

    def test_the_gate_names_the_folder_as_its_bucket(self):
        store = core.load("evidence_store", "files", bucket=str(self.dir / "e2"))
        self.assertEqual(store.root, (self.dir / "e2").resolve())


class PretendPostgres:
    """A connection that records each statement and answers SELECTs from what it was given."""

    def __init__(self, rows=()):
        self.statements, self.rows, self.closed = [], list(rows), False

    def cursor(self):
        conn = self

        class Cursor:
            def execute(self, sql, params=()):
                conn.statements.append((sql, params))

            def fetchall(self):
                return conn.rows

        return Cursor()

    def close(self):
        self.closed = True


class PostgresTest(unittest.TestCase):
    def test_write_is_one_row_with_the_whole_record_and_its_columns(self):
        conn = PretendPostgres()
        sink = Postgres(dsn="postgresql://example", connect=lambda dsn, t: conn)
        record = {"task": "e1.s1", "team": "evals", "key": "evals_candidate", "name": "next", "model": "vertex_ai/x",
                  "ok": False, "cost_usd": 0.25, "input_tokens": 10, "output_tokens": "7", "filters": ["sdp"]}
        sink.write(record)
        [(sql, params)] = conn.statements
        self.assertTrue(sql.startswith("INSERT INTO llm_usage (task, team, key, name, model, ok, cost_usd"), sql)
        self.assertEqual(params[:9], ("e1.s1", "evals", "evals_candidate", "next", "vertex_ai/x", False, 0.25, 10, 7))
        self.assertEqual(json.loads(params[9]), record)
        self.assertNotIn("e1.s1", sql)  # values are parameters

    def test_query_filters_are_parameters_and_a_prefix_is_escaped(self):
        import datetime

        at = datetime.datetime(2026, 12, 1, 10, 0, tzinfo=datetime.timezone.utc)
        conn = PretendPostgres(rows=[({"task": "e_1.s1", "cost_usd": 0.1}, at)])
        sink = Postgres(dsn="postgresql://example", connect=lambda dsn, t: conn, limit=50)
        rows = list(sink.query(team="evals'; DROP", task_prefix="e_1%", since="2026-12-01T00:00:00Z"))
        self.assertEqual(rows, [{"task": "e_1.s1", "cost_usd": 0.1, "_at": "2026-12-01T10:00:00+00:00"}])
        sql, params = conn.statements[0]
        self.assertNotIn("DROP", sql)
        self.assertEqual(params, ("evals'; DROP", "e\\_1\\%%", "2026-12-01T00:00:00Z"))
        self.assertIn("task LIKE %s ESCAPE", sql)
        self.assertTrue(sql.endswith("ORDER BY at, id LIMIT 50"), sql)
        list(sink.query())
        self.assertNotIn("WHERE", conn.statements[1][0])

    def test_a_dropped_connection_is_opened_again_once(self):
        made = []

        class Dropped(PretendPostgres):
            def cursor(self):
                raise OSError("connection lost")

        def connect(dsn, t):
            made.append(dsn)
            return Dropped() if len(made) == 1 else PretendPostgres()

        sink = Postgres(dsn="postgresql://example", connect=connect)
        sink.write({"task": None, "ok": True})
        self.assertEqual(len(made), 2)

    def test_the_connection_string_is_a_reference_never_a_setting_value(self):
        d = Path(tempfile.mkdtemp())
        try:
            (d / "dsn").write_text("postgresql://from-file\n")
            self.assertEqual(Postgres(dsn_file=str(d / "dsn")).dsn(), "postgresql://from-file")
            os.environ["ONEDOORAI_TEST_DSN_X"] = "postgresql://from-env"
            self.assertEqual(Postgres(dsn_env="ONEDOORAI_TEST_DSN_X").dsn(), "postgresql://from-env")
            with self.assertRaises(ValueError):
                Postgres(dsn_env="ONEDOORAI_TEST_DSN_NONE").dsn()
            with self.assertRaises(ValueError):
                Postgres(table="llm_usage; DROP TABLE x")
        finally:
            os.environ.pop("ONEDOORAI_TEST_DSN_X", None)
            shutil.rmtree(d, ignore_errors=True)

    def test_a_failing_database_never_fails_a_call(self):
        def connect(dsn, t):
            raise OSError("no database")

        before = core.FAILED_WRITES["count"]
        self.assertFalse(core.write_cost(Postgres(dsn="postgresql://example", connect=connect), {"ok": True}))
        self.assertEqual(core.FAILED_WRITES["count"], before + 1)


@unittest.skipUnless(os.environ.get("ONEDOORAI_TEST_PG"), "ONEDOORAI_TEST_PG (a PostgreSQL to test against) is not set")
class UsageDatabaseInitTest(unittest.TestCase):
    """The AWS edition's dbinit (runner MODE=dbinit) against a real PostgreSQL: the database, the table and the two
    roles; run twice it changes nothing but the passwords; the writer may only INSERT, the reader only SELECT."""

    def test_made_once_kept_on_a_second_run_and_each_role_does_only_its_job(self):
        import psycopg

        from onedoorai.adapters.cost_sink.postgres import _with_database, init_database

        admin = os.environ["ONEDOORAI_TEST_PG"]
        base = admin.split("://", 1)[1].split("@", 1)[1].rsplit("/", 1)[0]
        writer = f"postgresql://usage_writer:w-pass-1@{base}/usage_init_test"
        reader = f"postgresql://usage_reader:r-pass-1@{base}/usage_init_test"
        first = init_database(admin, writer, reader, database="usage_init_test")
        second = init_database(admin, writer, reader, database="usage_init_test")
        self.assertEqual([r["action"] for r in second["roles"]], ["password set", "password set"])
        self.assertEqual(first["database"], "usage_init_test")
        with psycopg.connect(writer, autocommit=True) as w:
            w.execute("INSERT INTO llm_usage (team, ok, record) VALUES ('t', true, '{}')")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                w.execute("SELECT * FROM llm_usage")
        with psycopg.connect(reader, autocommit=True) as r:
            self.assertGreaterEqual(r.execute("SELECT count(*) FROM llm_usage").fetchone()[0], 1)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                r.execute("INSERT INTO llm_usage (team, ok, record) VALUES ('t', true, '{}')")
        with psycopg.connect(_with_database(admin, "postgres"), autocommit=True) as c:
            c.execute("DROP DATABASE IF EXISTS usage_init_test WITH (FORCE)")

    def test_the_six_cost_report_views_as_on_bigquery_readable_by_the_reader_only(self):
        import json
        import pathlib

        import psycopg

        from onedoorai.adapters.cost_sink.postgres import _with_database, init_database

        admin = os.environ["ONEDOORAI_TEST_PG"]
        base = admin.split("://", 1)[1].split("@", 1)[1].rsplit("/", 1)[0]
        writer = f"postgresql://usage_writer:w-pass-1@{base}/usage_views_test"
        reader = f"postgresql://usage_reader:r-pass-1@{base}/usage_views_test"
        init_database(admin, writer, reader, database="usage_views_test")
        rows = [  # team, key, name, model, ok, cost, in, out, task, record
            ("support", "support", "support-chat", "nova-micro", True, 0.25, 10, 5, None, {"location": "eu-north-1"}),
            ("support", "support", "support-chat", "nova-micro", True, 0.5, 20, 5, "t1", {"location": "eu-north-1"}),
            ("support", "support", "support-chat", None, False, None, None, None, None,
             {"error": "BadRequestError", "error_code": "400"}),
            ("dev", "dev.ana", "dev-code", "nova-lite", True, 1.0, 100, 50, None, {"location": "eu-west-1"}),
        ]
        with psycopg.connect(writer, autocommit=True) as w:
            for t, k, n, m, ok, c, i, o, task, rec in rows:
                w.execute("INSERT INTO llm_usage (at, team, key, name, model, ok, cost_usd, input_tokens, output_tokens, task, record)"
                          " VALUES ('2026-12-16T10:00:00Z', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                          (t, k, n, m, ok, c, i, o, task, json.dumps(rec)))
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                w.execute("SELECT * FROM usage_by_team_day")
        names = sorted(p.stem for p in pathlib.Path(__file__).resolve().parents[1].joinpath("docs", "reports").glob("*.sql"))
        with psycopg.connect(reader, autocommit=True) as r:
            for view in names:  # every BigQuery report has its PostgreSQL view
                r.execute(f"SELECT * FROM {view}").fetchall()
            day = {t: (calls, fails, ins, cost) for _, t, calls, fails, ins, _, cost in
                   r.execute("SELECT * FROM usage_by_team_day").fetchall()}
            self.assertEqual(day["support"][:3], (3, 1, 30))
            self.assertEqual(float(day["support"][3]), 0.75)
            month = r.execute("SELECT month::text, team, cost_usd FROM usage_by_team_month WHERE team = 'dev'").fetchone()
            self.assertEqual((month[0], month[1], float(month[2])), ("2026-12-01", "dev", 1.0))
            self.assertEqual(sorted(r.execute("SELECT location FROM usage_by_model_place").fetchall()),
                             [("eu-north-1",), ("eu-west-1",)])
            self.assertEqual(r.execute("SELECT task, calls FROM usage_by_task").fetchall(), [("t1", 1)])
            self.assertEqual(r.execute("SELECT error, error_code, calls FROM failures_by_kind").fetchall(),
                             [("BadRequestError", "400", 1)])
            self.assertEqual(r.execute("SELECT person_key, calls FROM usage_by_person_month").fetchall(), [("dev.ana", 1)])
        with psycopg.connect(_with_database(admin, "postgres"), autocommit=True) as c:
            c.execute("DROP DATABASE IF EXISTS usage_views_test WITH (FORCE)")


@unittest.skipUnless(os.environ.get("ONEDOORAI_TEST_PG"), "ONEDOORAI_TEST_PG (a PostgreSQL to test against) is not set")
class RealPostgresTest(unittest.TestCase):
    """Against a real PostgreSQL (CI: a postgres:16 service container): the table, writes, the reader, the task index."""

    def setUp(self):
        import uuid

        self.table = "t_" + uuid.uuid4().hex[:12]
        self.sink = Postgres(dsn=os.environ["ONEDOORAI_TEST_PG"], table=self.table)
        self.sink.create()

    def tearDown(self):
        self.sink._cursor_run(f"DROP TABLE IF EXISTS {self.table}")

    def test_write_then_query_by_team_task_prefix_and_time(self):
        for i in range(30):
            self.sink.write({"task": f"evalid_{i % 3}.sample{i}", "team": "evals" if i % 2 else "orders", "ok": True,
                             "cost_usd": 0.001 * i, "input_tokens": i, "output_tokens": 1, "usage_known": True})
        rows = list(self.sink.query(team="evals"))
        self.assertEqual(len(rows), 15)
        self.assertTrue(all(r["team"] == "evals" and r["_at"] for r in rows))
        # "_" in the prefix is a character, not a wildcard: evalid_1 never matches evalidX1
        self.sink.write({"task": "evalidX1.sampleZ", "team": "evals", "ok": True})
        got = list(self.sink.query(task_prefix="evalid_1."))
        self.assertEqual(len(got), 10)
        self.assertTrue(all(r["task"].startswith("evalid_1.") for r in got))
        self.assertEqual(list(self.sink.query(since="2999-01-01T00:00:00Z")), [])

    def test_aggregate_adds_up_refusals_and_runs(self):
        # 1.1.4: the sums the dashboard asks for, worked out by PostgreSQL itself
        rows = [{"task": "evalA.s1", "team": "evals", "ok": True, "cost_usd": 0.5, "cloud": "gcp"},
                {"task": "evalA.s2", "team": "evals", "ok": True, "cost_usd": 0.25, "cloud": "local"},
                {"task": "evalA.s3", "team": "evals", "ok": False, "cost_usd": 1.0, "usage_known": False},
                {"task": "evalB.s1", "team": "evals", "ok": True, "cost_usd": None},
                {"task": "x.1", "team": "orders", "ok": False, "filters": ["sdp", "pi_and_jailbreak"]},
                {"task": "x.2", "team": "orders", "ok": False, "filters": ["sdp"]},
                {"task": "x.3", "team": "orders", "ok": False, "error_code": "503", "filters": None},
                {"task": "x.4", "team": "orders", "ok": False, "error_code": "403"},
                {"task": None, "team": None, "ok": False, "filters": ["sdp"]}]
        for r in rows:
            self.sink.write(r)
        refusals = sorted((r["team"], r["filter"], r["calls"]) for r in self.sink.aggregate("refusals"))
        self.assertEqual(refusals, [("orders", "guardrail_unavailable", 1), ("orders", "pi_and_jailbreak", 1),
                                    ("orders", "sdp", 2), ("unknown", "sdp", 1)])
        self.assertEqual(self.sink.aggregate("refusals", team="evals"), [])
        runs = {r["prefix"]: r for r in self.sink.aggregate("by_task_prefix", team="evals")}
        self.assertEqual(set(runs), {"evalA", "evalB"})
        a = runs["evalA"]
        self.assertEqual((a["calls"], a["unknown"], a["clouds"]), (3, 1, ["gcp", "local"]))
        self.assertAlmostEqual(a["cost_usd"], 0.75)  # an unknown usage is not added
        self.assertEqual((runs["evalB"]["calls"], runs["evalB"]["unknown"]), (1, 1))
        self.assertEqual([r["prefix"] for r in self.sink.aggregate("by_task_prefix", prefixes=["evalB"])], ["evalB"])
        self.assertEqual(self.sink.aggregate("by_task_prefix", since="2999-01-01T00:00:00Z"), [])
        with self.assertRaises(ValueError):
            self.sink.aggregate("anything else")

    def test_the_task_query_uses_the_task_index(self):
        for i in range(2000):
            self.sink.write({"task": f"e{i:05d}.s", "team": "evals", "ok": True})
        self.sink._cursor_run(f"ANALYZE {self.table}")
        plan = self.sink._cursor_run(f"EXPLAIN SELECT record FROM {self.table} WHERE task LIKE %s ESCAPE '\\'",
                                     ("e00042.%",), fetch=True)
        text = " ".join(r[0] for r in plan)
        self.assertIn(f"{self.table}_task", text, text)


class BigQueryAggregateTest(unittest.TestCase):
    def test_the_sums_are_asked_with_the_cap_and_parameters_and_read_back(self):
        from onedoorai.adapters.cost_sink.bigquery import BigQuery

        sent = []

        def http(method, url, body=None, headers=None, **kw):
            sent.append(body)
            if "filter_name" in body["query"]:
                return 200, json.dumps({"jobComplete": True, "schema": {"fields": [{"name": "team"}, {"name": "filter_name"}, {"name": "calls"}]},
                                        "rows": [{"f": [{"v": "orders"}, {"v": "sdp"}, {"v": "3"}]}]}).encode()
            return 200, json.dumps({"jobComplete": True, "schema": {"fields": [{"name": n} for n in ("prefix", "calls", "cost_usd", "unknown", "clouds")]},
                                    "rows": [{"f": [{"v": "evalA"}, {"v": "2"}, {"v": "0.5"}, {"v": "1"}, {"v": [{"v": "gcp"}]}]}]}).encode()

        b = BigQuery("p.ds", http=http, token=lambda: "t", max_bytes=12345)
        self.assertEqual(b.aggregate("refusals", team="orders", since="2026-01-01"), [{"team": "orders", "filter": "sdp", "calls": 3}])
        self.assertEqual(b.aggregate("by_task_prefix", prefixes=["evalA"]),
                         [{"prefix": "evalA", "calls": 2, "cost_usd": 0.5, "unknown": 1, "clouds": ["gcp"]}])
        for body in sent:
            self.assertEqual(body["maximumBytesBilled"], "12345")
            self.assertIn("GROUP BY", body["query"])
            self.assertNotIn("orders", body["query"])  # values are parameters, never in the SQL
        self.assertEqual({q["name"]: q["parameterValue"].get("value") for q in sent[0]["queryParameters"]}["team"], "orders")
        arr = [q for q in sent[1]["queryParameters"] if q["name"] == "prefixes"][0]
        self.assertEqual(arr["parameterValue"]["arrayValues"], [{"value": "evalA"}])
        with self.assertRaises(ValueError):
            b.aggregate("anything else")


class BigQueryNamesTest(unittest.TestCase):
    def test_no_reserved_keyword_is_used_as_a_name(self):
        # live test 1.1.4: "AS at" made every read fail ("Syntax error: Unexpected keyword AT"); the pretend BigQuery
        # cannot see it, so the query's own names are checked against GoogleSQL's reserved keywords
        import re

        from onedoorai.adapters.cost_sink.bigquery import AGG_SQL, SQL

        reserved = set("""ALL AND ANY ARRAY AS ASC ASSERT_ROWS_MODIFIED AT BETWEEN BY CASE CAST COLLATE CONTAINS CREATE CROSS
            CUBE CURRENT DEFAULT DEFINE DESC DISTINCT ELSE END ENUM ESCAPE EXCEPT EXCLUDE EXISTS EXTRACT FALSE FETCH FOLLOWING
            FOR FROM FULL GROUP GROUPING GROUPS HASH HAVING IF IGNORE IN INNER INTERSECT INTERVAL INTO IS JOIN LATERAL LEFT
            LIKE LIMIT LOOKUP MERGE NATURAL NEW NO NOT NULL NULLS OF ON OR ORDER OUTER OVER PARTITION PRECEDING PROTO
            QUALIFY RANGE RECURSIVE RESPECT RIGHT ROLLUP ROWS SELECT SET SOME STRUCT TABLESAMPLE THEN TO TREAT TRUE
            UNBOUNDED UNION UNNEST USING WHEN WHERE WINDOW WITH WITHIN""".split())
        names = re.findall(r"\bAS\s+([A-Za-z_][A-Za-z0-9_]*)", SQL + "".join(AGG_SQL.values()))
        self.assertTrue(names)
        self.assertEqual([n for n in names if n.upper() in reserved], [])


class BigQueryTimeAndCapTest(unittest.TestCase):
    def test_the_time_comes_back_and_the_byte_cap_is_sent_when_set(self):
        calls = []

        def http(method, url, body=None, headers=None, **kw):
            calls.append(body)
            return 200, json.dumps({"jobComplete": True, "rows": [{"f": [{"v": json.dumps({"task": "e1.s1"})},
                                                                         {"v": "2026-12-01T10:00:00.000000Z"}]}]}).encode()

        rows = list(BigQuery("your-project-id.llm_usage", http=http, token=token, max_bytes=10 ** 9).query())
        self.assertEqual(rows, [{"task": "e1.s1", "_at": "2026-12-01T10:00:00.000000Z"}])
        self.assertEqual(calls[0]["maximumBytesBilled"], "1000000000")
        list(BigQuery("your-project-id.llm_usage", http=http, token=token).query())
        self.assertNotIn("maximumBytesBilled", calls[1])  # unset by default: as in 1.1.3


if __name__ == "__main__":
    unittest.main(verbosity=2)
