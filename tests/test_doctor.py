"""1.1.6 (D7): onedoorai doctor checks each vLLM endpoint's /v1/models; the key is sent, never printed."""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from onedoorai import doctor  # noqa: E402

CATALOGUE = {"models": {
    "qwen3-vllm": {"provider": "vllm", "endpoint": "http://vllm:8000/", "served_name": "Qwen/Qwen3-0.6B"},
    "keyed": {"provider": "vllm", "endpoint": "https://v.example.com", "key_env": "VLLM_API_KEY_A"},
    "gone": {"provider": "vllm", "endpoint": "https://gone.example.com"},
    "gemini-3.5-flash": {"provider": "gemini"},
}}


class DoctorTest(unittest.TestCase):
    def get(self, url, key=None):
        self.calls.append((url, key))
        if "gone" in url:
            raise urllib.error.URLError("refused")
        if "v.example.com" in url:
            return {"data": [{"id": "something-else"}]}
        return {"data": [{"id": "Qwen/Qwen3-0.6B"}]}

    def setUp(self):
        self.calls = []

    def test_each_vllm_endpoint_is_asked_for_its_models(self):
        got = doctor.check_vllm(CATALOGUE, self.get, {"VLLM_API_KEY_A": "secret-a"})
        self.assertEqual([(m, ok) for m, ok, _ in got], [("gone", False), ("keyed", False), ("qwen3-vllm", True)])
        self.assertIn(("http://vllm:8000/v1/models", None), self.calls)
        self.assertIn(("https://v.example.com/v1/models", "secret-a"), self.calls)
        self.assertIn("does not serve keyed", got[1][2])

    def test_a_missing_key_is_reported_without_a_call(self):
        got = doctor.check_vllm({"models": {"keyed": CATALOGUE["models"]["keyed"]}}, self.get, {})
        self.assertEqual(got, [("keyed", False, "VLLM_API_KEY_A is not set here")])
        self.assertEqual(self.calls, [])

    def test_the_command_prints_lines_and_never_the_key(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "catalogue.yaml"), "w", encoding="utf-8") as f:
                json.dump({"models": {"keyed": CATALOGUE["models"]["keyed"]}}, f)  # JSON is YAML
            out = io.StringIO()
            with mock.patch.object(doctor, "_get", self.get), mock.patch.dict(os.environ, {"VLLM_API_KEY_A": "secret-a"}), redirect_stdout(out):
                code = doctor.main(["--settings", d])
        self.assertEqual(code, 1)
        self.assertEqual(self.calls, [("https://v.example.com/v1/models", "secret-a")])
        self.assertNotIn("secret-a", out.getvalue())
        self.assertEqual(json.loads(out.getvalue().splitlines()[0])["check"], "vllm")


if __name__ == "__main__":
    unittest.main()
