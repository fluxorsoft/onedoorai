"""Model facts for evaluators, with the real LiteLLM (the gateway runs with MODEL_INFO_ON=1, the developers' door without):
GATEWAY=http://... DEVELOPER=http://... python test_model_info.py"""
import json
import os
import unittest
import urllib.error
import urllib.request

GATEWAY, DEVELOPER = os.environ["GATEWAY"], os.environ["DEVELOPER"]
ALLOWED = {"base_model", "max_input_tokens", "max_output_tokens", "input_cost_per_token", "output_cost_per_token",
           "cache_read_input_token_cost", "cache_creation_input_token_cost", "supports_reasoning",
           "supports_function_calling", "supports_vision", "supports_response_schema", "mode"}


def get(base, path, key="sk-test"):
    r = urllib.request.Request(base + path, headers={"Authorization": "Bearer " + key} if key else {})
    try:
        with urllib.request.urlopen(r, timeout=30) as a:
            return a.status, a.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


class ModelInfoTest(unittest.TestCase):
    def test_the_answer_holds_only_aliases_and_allowed_facts(self):
        status, body = get(GATEWAY, "/v1/model/info")
        self.assertEqual(status, 200, body[:300])
        rows = json.loads(body)["data"]
        self.assertIn("pretend", {r["model_name"] for r in rows})
        for r in rows:
            self.assertEqual(set(r), {"model_name", "model_info"})
            self.assertLessEqual(set(r["model_info"]), ALLOWED, r)
        for secret in ("a plain answer", "BLOCKWORD", "mock_response", "127.0.0.1", "api_base", "api_key", "sk-test",
                       "litellm_params", '"id"', "team_id"):
            self.assertNotIn(secret, body, secret)

    def test_no_key_no_facts_and_no_query(self):
        status, body = get(GATEWAY, "/v1/model/info", key=None)
        self.assertEqual(status, 401, body)
        self.assertEqual(json.loads(body)["error"]["message"], "model facts are not available")
        self.assertEqual(get(GATEWAY, "/v1/model/info?litellm_model_id=x")[0], 400)
        for path in ("/model/info", "/v2/model/info", "/key/info", "/team/info"):
            self.assertEqual(get(GATEWAY, path)[0], 404, path)

    def test_not_on_the_developers_door(self):
        self.assertEqual(get(DEVELOPER, "/v1/model/info")[0], 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
