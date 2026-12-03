"""Requirement A (1.1.6): a 1.1.5 Google deployment keeps working with the same settings.

The agents' map: the Google edition reads the same Secret Manager secret `<project>/<name>-agents`, with the same request,
as 1.1.5's gateway did; a 1.1.5 map (keyed by service account email) gives the same agent and key.
"""
import base64
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from onedoorai.adapters.key_store.secret_manager import SecretManager  # noqa: E402

# The exact request 1.1.5's gateway made (src/onedoorai/litellm/identity.py, Identities._read_secret).
PATH_115 = "https://secretmanager.googleapis.com/v1/projects/example-project/secrets/llmgw-agents/versions/latest:access"
MAP_115 = {"bot@example-project.iam.gserviceaccount.com": {"key": "sk-agent", "team": "payments", "agent": "bot"}}


class _Answer(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _pretend_secret_manager(seen):
    def urlopen(req, timeout=None):
        seen.append((req.full_url, dict(req.header_items())))
        body = {"payload": {"data": base64.b64encode(json.dumps(MAP_115).encode()).decode()}}
        return _Answer(json.dumps(body).encode())
    return urlopen


class AgentsMapCompatibilityTest(unittest.TestCase):
    def test_the_secret_manager_key_store_reads_the_1_1_5_secret_with_the_same_request(self):
        seen = []
        with mock.patch("urllib.request.urlopen", _pretend_secret_manager(seen)):
            value = SecretManager(token=lambda: "t").read("example-project", "llmgw-agents")
        self.assertEqual([u for u, _ in seen], [PATH_115])
        self.assertEqual(seen[0][1].get("Authorization"), "Bearer t")
        self.assertEqual(json.loads(value), MAP_115)

    def test_the_gateway_reads_the_map_through_the_key_store_with_the_1_1_5_request(self):
        from onedoorai.litellm.identity import Identities

        seen = []
        secret = _pretend_secret_manager(seen)

        def urlopen(req, timeout=None):
            if "computeMetadata" in req.full_url:  # the metadata server's token, as 1.1.5 asked for it
                seen.append((req.full_url, dict(req.header_items())))
                return _Answer(json.dumps({"access_token": "meta-token", "expires_in": 3600}).encode())
            return secret(req, timeout)
        with mock.patch("urllib.request.urlopen", urlopen), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KEY_STORE", None)
            ids = Identities("https://gw.example.com", "example-project/llmgw-agents")
            self.assertEqual(ids.agents(), MAP_115)
        urls = [u for u, _ in seen]
        self.assertTrue(urls[0].endswith("/computeMetadata/v1/instance/service-accounts/default/token"))
        self.assertEqual(urls[1:], [PATH_115])
        self.assertEqual(seen[1][1].get("Authorization"), "Bearer meta-token")

    def test_a_1_1_5_map_gives_the_same_agent_and_key(self):
        from onedoorai.litellm.identity import Identities

        ids = Identities("https://gw.example.com", "example-project/llmgw-agents",
                         read_map=lambda: json.dumps(MAP_115))
        claims = {"iss": "https://accounts.google.com", "email": "bot@example-project.iam.gserviceaccount.com",
                  "email_verified": True}
        with mock.patch.object(Identities, "verify", lambda self, token: claims):
            key, entry = ids.key_for("eyJ.a.b")
        self.assertEqual(key, "sk-agent")
        self.assertEqual(entry["agent"], "bot")


if __name__ == "__main__":
    unittest.main()
