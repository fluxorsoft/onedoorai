"""The adapter registry, the rules the core enforces, and each Google Cloud adapter's conformance with pretend services.

No cloud call: every adapter gets a pretend HTTP service and a pretend token. The identity tests need google-auth and
cryptography (as in the gateway image) and are skipped without them.
"""
import asyncio
import io
import json
import re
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
        with self.assertRaisesRegex(core.SettingsError, "no guardrail adapter 'presidio' is installed"):
            core.load("guardrail", "presidio")
        with self.assertRaisesRegex(core.SettingsError, "not a kind of adapter"):
            core.installed("vector_store")
        self.assertEqual(core.problems({"guardrail": "model-armor", "evidence_store": {"name": "gcs", "bucket": "b"}}), [])
        reasons = core.problems({"guardrail": "presidio", "evidence_store": {"name": "s3"}, "vector_store": "x"})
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
