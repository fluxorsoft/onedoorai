"""The open edition's model providers (since 1.1.5): gemini (the Gemini API) and ollama. Rows, checks and prices without
LiteLLM; and, where LiteLLM is installed (the gateway's own version, 1.110.3), the rows called through LiteLLM's router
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


class SameRowsAsCloudsVmTest(unittest.TestCase):
    """The adapters and clouds/vm (Terraform) make the same rows for settings/open-example: both are compared with
    clouds/vm/files/tests/rows.json (the Terraform side in clouds/vm/files/files.tftest.hcl)."""

    def test_the_example_settings_rows(self):
        import yaml

        folder = ROOT / "settings" / "open-example"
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
        want = {r["model_name"]: r for r in json.loads((ROOT / "clouds/vm/files/tests/rows.json").read_text(encoding="utf-8"))}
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


if __name__ == "__main__":
    unittest.main()
