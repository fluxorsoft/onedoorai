"""Requirement C (1.1.6): the open edition's parts import and work with no Google library installed.

Each module below is imported in a fresh interpreter with `google`, `google.auth` and `google.cloud` blocked by an import
hook. New open-edition modules (the oidc identity adapter, the key desk, the vllm provider) are added as they are built.
"""
import os
import subprocess
import sys
import unittest

SRC = os.path.join(os.path.dirname(__file__), "..", "src")

OPEN_MODULES = [
    "onedoorai.adapters.key_store.files",
    "onedoorai.adapters.evidence_store.s3",
    "onedoorai.adapters.evidence_store.files",
    "onedoorai.adapters.model_provider.ollama",
    "onedoorai.adapters.identity.oidc",
    "onedoorai.keydesk",
    "onedoorai.adapters.model_provider.gemini",
    "onedoorai.adapters.cost_sink.postgres",
]

BLOCK = """
import importlib.abc, sys
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name == "google" or name.startswith("google."):
            raise ImportError("blocked: " + name)
sys.meta_path.insert(0, Block())
import importlib
importlib.import_module(sys.argv[1])
"""


class PortableTest(unittest.TestCase):
    def test_the_hook_blocks_google(self):
        r = subprocess.run([sys.executable, "-c", BLOCK, "google.auth"], capture_output=True, text=True,
                           env={**os.environ, "PYTHONPATH": SRC})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("blocked: google", r.stderr)

    def test_open_edition_modules_import_without_google(self):
        for name in OPEN_MODULES:
            with self.subTest(module=name):
                r = subprocess.run([sys.executable, "-c", BLOCK, name], capture_output=True, text=True,
                                   env={**os.environ, "PYTHONPATH": SRC})
                self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
