"""1.1.6 G1: a door reads only the provider keys its rows need, so an Ollama-only door starts with no Gemini key."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "src"))

from onedoorai.litellm.guard import keys_from_files, keys_needed  # noqa: E402

OLLAMA_ONLY = """model_list:
  - model_name: small
    litellm_params: {model: ollama_chat/qwen3:0.6b, api_base: os.environ/OLLAMA_API_BASE}
"""
WITH_GEMINI = OLLAMA_ONLY + """  - model_name: fast
    litellm_params: {model: gemini/gemini-2.5-flash, api_key: os.environ/GEMINI_API_KEY}
"""


class KeysNeededTest(unittest.TestCase):
    def config(self, d, text):
        p = Path(d) / "config.yaml"
        p.write_text(text)
        return ["litellm", "--config", str(p), "--port", "8080"]

    def test_the_names_come_from_the_rows(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(keys_needed(self.config(d, OLLAMA_ONLY)), {"OLLAMA_API_BASE"})
            self.assertEqual(keys_needed(self.config(d, WITH_GEMINI)), {"OLLAMA_API_BASE", "GEMINI_API_KEY"})
        self.assertIsNone(keys_needed(["litellm", "--port", "8080"]))

    def test_an_ollama_only_door_starts_with_no_gemini_key_stored(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"GEMINI_API_KEY_SECRET": "platform/gemini-api-key", "KEY_STORE_DIR": d}
            self.assertEqual(keys_from_files(env, needed=keys_needed(self.config(d, OLLAMA_ONLY))), [])
            self.assertNotIn("GEMINI_API_KEY", env)

    def test_a_gemini_row_still_needs_its_key(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"GEMINI_API_KEY_SECRET": "platform/gemini-api-key", "KEY_STORE_DIR": d}
            with self.assertRaises(SystemExit):
                keys_from_files(env, needed=keys_needed(self.config(d, WITH_GEMINI)))


if __name__ == "__main__":
    unittest.main()
