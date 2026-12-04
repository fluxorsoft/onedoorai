"""The open edition's model providers (since 1.1.5): gemini (the Gemini API) and ollama. Rows, checks and prices without
LiteLLM; and, where LiteLLM is installed (the gateway's own version, 1.112.1), the rows called through LiteLLM's router
against a pretend Gemini API and a pretend Ollama on 127.0.0.1, so the rows are known to work, keys by reference."""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from onedoorai.core import adapters as core  # noqa: E402

try:
    import litellm  # noqa: F401
except ImportError:
    litellm = None

CATALOGUE = {"models": {
    "gemini-3.5-flash": {"provider": "gemini", "locations": ["global"], "price": {"input": 0.3, "output": 2.5},
                         "context_length": 1048576, "timeout_seconds": 30},
    "gemini-3.8-flash": {"provider": "gemini", "locations": ["global"]},
    "qwen3-0.6b": {"provider": "ollama", "locations": ["local"]},
    "priced-local": {"provider": "ollama", "locations": ["local"], "price": {"input": 0.01, "output": 0.02}},
    "qwen3:0.6b": {"provider": "ollama", "locations": ["local"]},
    "on-vertex": {"locations": ["eu"]},
    "qwen3-vllm": {"provider": "vllm", "endpoint": "http://vllm:8000/", "served_name": "Qwen/Qwen3-0.6B", "licence": "Apache-2.0",
                   "locations": ["on-prem-eu", "on-prem-uk"], "price": {"gpu_hour_usd": 0.35, "tokens_per_hour": 700000,
                                                                       "estimated_on": "2026-12-03", "basis": "a load test"}},
    "keyed-vllm": {"provider": "vllm", "endpoint": "https://vllm.internal.example.com", "licence": "MIT", "key_env": "VLLM_API_KEY_A",
                   "locations": ["on-prem-eu"], "price": {"input": 0.1, "output": 0.2}},
    "free-vllm": {"provider": "vllm", "endpoint": "https://vllm.internal.example.com", "licence": "other:custom", "locations": ["on-prem-eu"]},
    "no-licence-vllm": {"provider": "vllm", "endpoint": "https://vllm.internal.example.com", "locations": ["on-prem-eu"]},
    "undated-vllm": {"provider": "vllm", "endpoint": "https://vllm.internal.example.com", "licence": "MIT", "locations": ["on-prem-eu"],
                     "price": {"gpu_hour_usd": 0.35, "tokens_per_hour": 700000}},
}}


class GeminiTest(unittest.TestCase):
    def setUp(self):
        self.p = core.load("model_provider", "gemini", catalogue=CATALOGUE)

    def test_it_meets_the_interface_for_any_cloud(self):
        self.assertIsInstance(self.p, core.ModelProvider)
        self.assertIsNone(self.p.cloud)

    def test_one_global_row_with_the_key_by_reference_and_the_catalogue_price(self):
        [d] = self.p.deployments("support", "chat", "gemini-3.5-flash", ["global"])
        self.assertEqual(d.model_name, "support-chat")
        self.assertEqual(dict(d.litellm_params), {"model": "gemini/gemini-3.5-flash", "api_key": "os.environ/GEMINI_API_KEY",
                                                  "timeout": "30", "stream_timeout": "30",
                                                  "input_cost_per_token": 0.3e-6, "output_cost_per_token": 2.5e-6})
        self.assertEqual(d.model_info["max_input_tokens"], 1048576)
        self.assertEqual(d.model_info["base_model"], "gemini/gemini-3.5-flash")
        [d] = self.p.deployments("support", "next", "gemini-3.8-flash", ["global"])
        self.assertNotIn("input_cost_per_token", d.litellm_params)  # no price: LiteLLM's own list
        self.assertEqual(d.litellm_params["timeout"], "45")

    def test_what_it_cannot_serve_is_refused_with_reasons(self):
        self.assertEqual(self.p.check("gemini-3.5-flash", ["global"]), [])
        self.assertEqual(self.p.check("gemini-3.5-flash", ["eu"]), ["model 'gemini-3.5-flash': the Gemini API runs in 'global' only, not 'eu'"])
        self.assertIn("not in the catalogue", self.p.check("nothing", ["global"])[0])
        self.assertIn("not gemini", self.p.check("on-vertex", ["global"])[0])
        self.assertEqual(self.p.check("gemini-3.5-flash", []), ["model 'gemini-3.5-flash': no location"])
        self.assertEqual(self.p.price("gemini-3.8-flash", "global"), None)


class OllamaTest(unittest.TestCase):
    def setUp(self):
        self.p = core.load("model_provider", "ollama", catalogue=CATALOGUE)

    def test_one_local_row_at_the_ollama_address_cost_zero_or_the_operators_price(self):
        [d] = self.p.deployments("orders", "local", "qwen3-0.6b", ["local"])
        self.assertEqual(dict(d.litellm_params), {"model": "ollama_chat/qwen3-0.6b", "api_base": "os.environ/OLLAMA_API_BASE",
                                                  "timeout": "120", "stream_timeout": "120",
                                                  "input_cost_per_token": 0.0, "output_cost_per_token": 0.0})
        [d] = self.p.deployments("orders", "priced", "priced-local", ["local"])
        self.assertEqual((d.litellm_params["input_cost_per_token"], d.litellm_params["output_cost_per_token"]), (0.01e-6, 0.02e-6))

    def test_what_it_cannot_serve_is_refused_with_reasons(self):
        self.assertEqual(self.p.check("qwen3-0.6b", ["local"]), [])
        self.assertEqual(self.p.check("qwen3-0.6b", ["global"]), ["model 'qwen3-0.6b': Ollama runs in 'local' only, not 'global'"])
        self.assertEqual(self.p.check("qwen3:0.6b", ["local"]), ["model 'qwen3:0.6b': name it without ':' (ollama cp qwen3:0.6b qwen3-0.6b)"])
        self.assertIn("not ollama", self.p.check("gemini-3.5-flash", ["local"])[0])


class VllmTest(unittest.TestCase):
    """1.1.6 (D7, D8): a model on the customer's own vLLM."""

    def setUp(self):
        self.p = core.load("model_provider", "vllm", catalogue=CATALOGUE)

    def test_it_meets_the_interface_for_any_cloud(self):
        self.assertIsInstance(self.p, core.ModelProvider)
        self.assertIsNone(self.p.cloud)

    def test_one_row_per_location_at_the_endpoint_with_the_licence_and_a_derived_price(self):
        rows = self.p.deployments("orders", "chat", "qwen3-vllm", ["on-prem-eu", "on-prem-uk"])
        self.assertEqual([(d.order, d.model_info["location"]) for d in rows], [(1, "on-prem-eu"), (2, "on-prem-uk")])
        d = rows[0]
        self.assertEqual(d.litellm_params["model"], "hosted_vllm/Qwen/Qwen3-0.6B")
        self.assertEqual(d.litellm_params["api_base"], "http://vllm:8000/v1")
        self.assertEqual(d.litellm_params["timeout"], "120")
        self.assertNotIn("api_key", d.litellm_params)
        self.assertEqual(d.model_info["licence"], "Apache-2.0")
        self.assertAlmostEqual(d.litellm_params["input_cost_per_token"], 0.35 / 700000)
        self.assertEqual(d.litellm_params["input_cost_per_token"], d.litellm_params["output_cost_per_token"])  # one blended price
        self.assertEqual(d.model_info["cost_basis"], {"gpu_hour_usd": 0.35, "tokens_per_hour": 700000.0, "estimated_on": "2026-12-03"})
        self.assertAlmostEqual(1000 * d.litellm_params["input_cost_per_token"], 0.0005, places=12)

    def test_a_configured_price_a_key_by_reference_and_no_price(self):
        [d] = self.p.deployments("orders", "k", "keyed-vllm", ["on-prem-eu"])
        self.assertEqual(d.litellm_params["api_key"], "os.environ/VLLM_API_KEY_A")
        self.assertAlmostEqual(d.litellm_params["input_cost_per_token"], 0.1e-6, places=15)
        self.assertAlmostEqual(d.litellm_params["output_cost_per_token"], 0.2e-6, places=15)
        self.assertNotIn("cost_basis", d.model_info)
        [d] = self.p.deployments("orders", "f", "free-vllm", ["on-prem-eu"])
        self.assertEqual((d.litellm_params["input_cost_per_token"], d.model_info["cost_basis"]), (0.0, "no price set"))

    def test_what_it_cannot_serve_is_refused_with_reasons(self):
        self.assertEqual(self.p.check("qwen3-vllm", ["on-prem-eu"]), [])
        self.assertIn("licence is required", self.p.check("no-licence-vllm", ["on-prem-eu"])[0])
        self.assertIn("needs estimated_on", " ".join(self.p.check("undated-vllm", ["on-prem-eu"])))
        self.assertIn("not offered in 'cloud'", self.p.check("qwen3-vllm", ["cloud"])[0])
        self.assertIn("not vllm", self.p.check("qwen3-0.6b", ["local"])[0])

    def test_the_door_loads_a_vllm_key_by_its_rows_name_only(self):
        from onedoorai.litellm import guard

        with mock.patch("onedoorai.adapters.key_store.files.Files.read", lambda self, w, n: "vllm-secret"):
            env = {"VLLM_API_KEY_A_SECRET": "platform/vllm-a", "OPENAI_API_KEY_SECRET": "platform/x", "KEY_STORE_DIR": "/k"}
            self.assertEqual(guard.keys_from_files(env, needed={"VLLM_API_KEY_A", "OPENAI_API_KEY"}), ["VLLM_API_KEY_A"])
            self.assertEqual(env["VLLM_API_KEY_A"], "vllm-secret")


class SameRowsAsCloudsVmTest(unittest.TestCase):
    """The adapters and clouds/vm (Terraform) make the same rows for settings/open-example: both are compared with
    clouds/vm/files/tests/rows.json (the Terraform side in clouds/vm/files/files.tftest.hcl)."""

    def test_the_example_settings_rows(self):
        self.same_rows(ROOT / "settings" / "open-example", "rows.json")

    def test_the_vllm_rows(self):
        self.same_rows(ROOT / "clouds/vm/files/tests/testdata/vllm", "rows-vllm.json")

    def same_rows(self, folder, expected):
        import yaml

        catalogue = yaml.safe_load((folder / "catalogue.yaml").read_text(encoding="utf-8"))
        rows = {}
        for f in sorted((folder / "teams").glob("*.yaml")):
            team = yaml.safe_load(f.read_text(encoding="utf-8"))
            for alias, m in team["models"].items():
                provider = core.load("model_provider", catalogue["models"][m["model"]]["provider"], catalogue=catalogue)
                self.assertEqual(provider.check(m["model"], m["locations"]), [])
                for d in provider.deployments(f.stem, alias, m["model"], m["locations"]):
                    rows[d.model_name] = {"model_name": d.model_name, "litellm_params": dict(d.litellm_params),
                                          "model_info": dict(d.model_info)}
        want = {r["model_name"]: r for r in json.loads((ROOT / "clouds/vm/files/tests" / expected).read_text(encoding="utf-8"))}
        self.assertEqual(set(rows), set(want))
        for name, row in want.items():
            for part in ("litellm_params", "model_info"):
                with self.subTest(name=name, part=part):
                    got = rows[name][part]
                    self.assertEqual(set(got), set(row[part]))
                    for k, v in row[part].items():
                        if isinstance(v, float):
                            self.assertAlmostEqual(got[k], v, places=15)
                        else:
                            self.assertEqual(got[k], v)


# ---- through LiteLLM -------------------------------------------------------------------------------------------------------
class Pretend(BaseHTTPRequestHandler):
    """The Gemini API's generateContent and Ollama's /api/chat, as far as LiteLLM calls them."""
    seen = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        Pretend.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        if ":generateContent" in self.path:
            ans = {"candidates": [{"content": {"role": "model", "parts": [{"text": "pretend gemini"}]}, "finishReason": "STOP"}],
                   "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2, "totalTokenCount": 7}}
        elif self.path == "/v1/chat/completions":  # a pretend vLLM (OpenAI-compatible)
            Pretend.vllm_calls = getattr(Pretend, "vllm_calls", 0) + 1
            if body.get("model") == "down":
                self.send_response(503)
                self.end_headers()
                return
            if body.get("model") == "missing":
                self.send_response(404)
                self.end_headers()
                return
            usage = {"prompt_tokens": 600, "completion_tokens": 400, "total_tokens": 1000}
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for chunk in ({"choices": [{"index": 0, "delta": {"role": "assistant", "reasoning_content": "thinking "}}]},
                              {"choices": [{"index": 0, "delta": {"content": "pretend vllm"}}]},
                              {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                              {"choices": [], "usage": usage}):
                    self.wfile.write(b"data: " + json.dumps({"id": "v1", "object": "chat.completion.chunk", "created": 1,
                                                             "model": body["model"], **chunk}).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")
                return
            ans = {"id": "v1", "object": "chat.completion", "created": 1, "model": body["model"],
                   "choices": [{"index": 0, "finish_reason": "stop",
                                "message": {"role": "assistant", "content": "pretend vllm", "reasoning_content": "thinking"}}],
                   "usage": usage}
        elif self.path == "/api/chat":
            ans = {"model": body.get("model"), "created_at": "2026-12-02T00:00:00Z", "done": True,
                   "message": {"role": "assistant", "content": "pretend ollama"}, "prompt_eval_count": 5, "eval_count": 2}
        else:
            self.send_response(404)
            self.end_headers()
            return
        data = json.dumps(ans).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@unittest.skipIf(litellm is None, "LiteLLM is not installed (the gateway's tests run these)")
class ThroughLiteLLMTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Pretend)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def router(self, rows):
        from litellm import Router

        return Router(model_list=[{"model_name": d.model_name, "litellm_params": dict(d.litellm_params),
                                   "model_info": dict(d.model_info)} for d in rows])

    def test_gemini_rows_call_the_api_with_the_key_from_the_environment(self):
        [d] = core.load("model_provider", "gemini", catalogue=CATALOGUE).deployments("support", "chat", "gemini-3.5-flash", ["global"])
        d = core.Deployment(d.model_name, {**d.litellm_params, "api_base": self.base}, d.model_info)  # the pretend API
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "pretend-gemini-key"}):
            r = self.router([d]).completion(model="support-chat", messages=[{"role": "user", "content": "hello"}])
        self.assertEqual(r.choices[0].message.content, "pretend gemini")
        path, headers, body = Pretend.seen[-1]
        self.assertEqual(path, "/models/gemini-3.5-flash:generateContent")
        self.assertEqual(headers.get("x-goog-api-key"), "pretend-gemini-key")
        self.assertEqual(body["contents"][0]["parts"][0]["text"], "hello")
        self.assertAlmostEqual(r._hidden_params.get("response_cost") or 0, 5 * 0.3e-6 + 2 * 2.5e-6, places=12)

    def test_ollama_rows_call_the_address_from_the_environment_at_no_cost(self):
        [d] = core.load("model_provider", "ollama", catalogue=CATALOGUE).deployments("orders", "local", "qwen3-0.6b", ["local"])
        with mock.patch.dict(os.environ, {"OLLAMA_API_BASE": self.base}):
            r = self.router([d]).completion(model="orders-local", messages=[{"role": "user", "content": "hello"}])
        self.assertEqual(r.choices[0].message.content, "pretend ollama")
        path, _, body = Pretend.seen[-1]
        self.assertEqual((path, body["model"]), ("/api/chat", "qwen3-0.6b"))
        self.assertEqual((r.usage.prompt_tokens, r.usage.completion_tokens), (5, 2))
        self.assertEqual(r._hidden_params.get("response_cost") or 0.0, 0.0)


    # ---- vLLM (1.1.6, D7, D8) ----
    def vllm_row(self, name="qwen3-vllm", **change):
        [d] = core.load("model_provider", "vllm", catalogue=CATALOGUE).deployments("orders", "chat", name, ["on-prem-eu"])
        return core.Deployment(d.model_name, {**d.litellm_params, "api_base": self.base + "/v1", **change}, d.model_info)

    def test_vllm_plain_answer_with_reasoning_and_the_derived_cost_exactly(self):
        r = self.router([self.vllm_row()]).completion(model="orders-chat", messages=[{"role": "user", "content": "hello"}])
        self.assertEqual(r.choices[0].message.content, "pretend vllm")
        self.assertEqual(getattr(r.choices[0].message, "reasoning_content", None), "thinking")
        path, _, body = Pretend.seen[-1]
        self.assertEqual((path, body["model"]), ("/v1/chat/completions", "Qwen/Qwen3-0.6B"))
        self.assertAlmostEqual(r._hidden_params.get("response_cost") or 0, 0.0005, places=12)  # 1,000 tokens at 0.35 / 700,000

    def test_vllm_streamed_with_the_usage_chunk(self):
        chunks = list(self.router([self.vllm_row()]).completion(model="orders-chat", stream=True, stream_options={"include_usage": True},
                                                                 messages=[{"role": "user", "content": "hello"}]))
        text = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
        self.assertEqual(text, "pretend vllm")
        used = [c.usage for c in chunks if getattr(c, "usage", None)]
        self.assertEqual((used[-1].prompt_tokens, used[-1].completion_tokens), (600, 400))

    def test_vllm_configured_price_and_key_by_reference(self):
        d = self.vllm_row("keyed-vllm")
        with mock.patch.dict(os.environ, {"VLLM_API_KEY_A": "pretend-vllm-key"}):
            r = self.router([d]).completion(model="orders-chat", messages=[{"role": "user", "content": "hello"}])
        self.assertEqual(Pretend.seen[-1][1].get("authorization"), "Bearer pretend-vllm-key")
        self.assertAlmostEqual(r._hidden_params.get("response_cost") or 0, 600 * 0.1e-6 + 400 * 0.2e-6, places=12)

    def test_vllm_404_is_an_error_and_503_falls_back(self):
        from litellm import Router

        with self.assertRaises(Exception):
            self.router([self.vllm_row(model="hosted_vllm/missing")]).completion(model="orders-chat", messages=[{"role": "user", "content": "x"}])
        down, up = self.vllm_row(model="hosted_vllm/down"), self.vllm_row()
        router = Router(model_list=[{"model_name": "orders-chat", "litellm_params": dict(down.litellm_params), "model_info": dict(down.model_info)},
                                    {"model_name": "orders-next", "litellm_params": dict(up.litellm_params), "model_info": dict(up.model_info)}],
                        fallbacks=[{"orders-chat": ["orders-next"]}], num_retries=0)
        r = router.completion(model="orders-chat", messages=[{"role": "user", "content": "hello"}])
        self.assertEqual(r.choices[0].message.content, "pretend vllm")


if __name__ == "__main__":
    unittest.main()
