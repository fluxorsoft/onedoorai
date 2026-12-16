"""1.1.6 (D6): the admin hop moves a vllm row's onedoorai_model_info into model_info; every other body passes as it was."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from onedoorai.admin import model_info_moved  # noqa: E402


class ModelInfoMovedTest(unittest.TestCase):
    def test_a_vllm_rows_model_info_leaves_litellm_params(self):
        info = {"licence": "Apache-2.0", "location": "europe-west2", "cost_basis": {"gpu_hour_usd": 0.35}}
        body = json.dumps({"model_name": "orders-derived", "litellm_params": {"model": "hosted_vllm/q", "onedoorai_model_info": info},
                           "model_info": {"display_name": "x"}}).encode()
        doc = json.loads(model_info_moved(body))
        self.assertNotIn("onedoorai_model_info", doc["litellm_params"])
        self.assertEqual(doc["model_info"], {"display_name": "x", **info})

    def test_as_json_text_too(self):
        body = json.dumps({"litellm_params": {"onedoorai_model_info": json.dumps({"licence": "MIT"})}}).encode()
        self.assertEqual(json.loads(model_info_moved(body))["model_info"], {"licence": "MIT"})

    def test_anything_else_is_unchanged_byte_for_byte(self):
        for body in (b"", b"not json", b'{"litellm_params": {"model": "vertex_ai/gemini"}}', b'{"note": "onedoorai_model_info"}'):
            self.assertIs(model_info_moved(body), body)



class AwsAdminTest(unittest.TestCase):
    """The AWS edition (ADMIN_IDENTITY=none): no identity token is asked for, so nothing calls Google's metadata server or
    the gcloud CLI; the admin service there answers only the runner's network."""

    def test_no_identity_is_added(self):
        from onedoorai import admin

        os.environ["ADMIN_IDENTITY"] = "none"
        try:
            self.assertIsNone(admin.identity())
        finally:
            del os.environ["ADMIN_IDENTITY"]


if __name__ == "__main__":
    unittest.main()
