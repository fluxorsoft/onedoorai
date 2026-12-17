"""The AWS edition's adapters against pretend AWS services: the credentials a task has (adapters/_aws.py), the Secrets
Manager key store, the Bedrock model provider and the Bedrock Guardrails guardrail. No network, no AWS account."""
import asyncio
import datetime
import hashlib
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from onedoorai.adapters import _aws  # noqa: E402
from onedoorai.adapters.guardrail.bedrock_guardrails import BedrockGuardrails, acted  # noqa: E402
from onedoorai.adapters.key_store.aws_secrets_manager import RETIRED, AwsSecretsManager  # noqa: E402
from onedoorai.adapters.model_provider.bedrock import Bedrock  # noqa: E402
from onedoorai.core import adapters as core  # noqa: E402

NOW = datetime.datetime(2026, 12, 16, 12, 0, tzinfo=datetime.timezone.utc)
STATIC = {"AWS_ACCESS_KEY_ID": "AKIDEXAMPLE", "AWS_SECRET_ACCESS_KEY": "secret", "AWS_REGION": "eu-north-1"}


class Recorder:
    """A pretend HTTP layer: records each call and answers with a function of it."""

    def __init__(self, answer):
        self.calls, self.answer = [], answer

    def __call__(self, method, url, body=None, headers=None, timeout=60):
        self.calls.append({"method": method, "url": url, "body": body, "headers": dict(headers or {})})
        return self.answer(method, url, body, dict(headers or {}))


class CredentialsTest(unittest.TestCase):
    def test_the_environment_comes_first(self):
        c = _aws.CredentialSource(environ=dict(STATIC, AWS_SESSION_TOKEN="tok")).get()
        self.assertEqual((c.access_key, c.secret_key, c.token), ("AKIDEXAMPLE", "secret", "tok"))
        self.assertNotIn("secret", repr(c))

    def test_the_task_role_is_fetched_and_refreshed_before_it_expires(self):
        expiry = [NOW + datetime.timedelta(hours=1)]

        def agent(method, url, body, headers):
            return 200, json.dumps({"AccessKeyId": "ASIA1", "SecretAccessKey": "s1", "Token": "t1",
                                    "Expiration": expiry[0].isoformat().replace("+00:00", "Z")}).encode()

        http = Recorder(agent)
        clock = [NOW]
        src = _aws.CredentialSource(environ={"AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": "/v2/credentials/abc"},
                                    http=http, clock=lambda: clock[0])
        self.assertEqual(src.get().token, "t1")
        src.get()
        self.assertEqual(len(http.calls), 1)  # cached
        self.assertEqual(http.calls[0]["url"], "http://169.254.170.2/v2/credentials/abc")
        clock[0] = NOW + datetime.timedelta(minutes=56)  # within five minutes of expiry: fetched again
        src.get()
        self.assertEqual(len(http.calls), 2)

    def test_no_credentials_is_an_error_not_a_guess(self):
        with self.assertRaises(core.AdapterError):
            _aws.CredentialSource(environ={}).get()

    def test_a_signed_call_carries_the_session_token(self):
        http = Recorder(lambda *a: (200, b"{}"))
        creds = _aws.Credentials("ASIA1", "s1", "t1")
        _aws.signed("POST", "https://secretsmanager.eu-north-1.amazonaws.com/", service="secretsmanager",
                    region="eu-north-1", credentials=creds, body=b"{}", http=http, clock=lambda: NOW)
        h = http.calls[0]["headers"]
        self.assertEqual(h["x-amz-security-token"], "t1")
        self.assertIn("x-amz-security-token", h["Authorization"].split("SignedHeaders=")[1].split(",")[0])
        self.assertIn("/20261216/eu-north-1/secretsmanager/aws4_request", h["Authorization"])

    def test_an_aws_error_keeps_its_type(self):
        def refuse(*a):
            raise _aws.HttpError(400, json.dumps({"__type": "com.amazonaws#ResourceNotFoundException",
                                                  "message": "no such secret"}).encode())

        with self.assertRaises(_aws.AwsError) as e:
            _aws.json_call("secretsmanager", "secretsmanager.GetSecretValue", {}, region="eu-north-1",
                           credentials=_aws.Credentials("a", "b"), http=refuse)
        self.assertEqual(e.exception.kind, "ResourceNotFoundException")


class PretendSecretsManager:
    """Enough of Secrets Manager's JSON API: versions with staging labels, as AWS moves them."""

    def __init__(self):
        self.secrets = {}  # name: [{"id", "value", "stages"}]
        self.kms = {}  # name: KmsKeyId given at creation
        self.n = 0

    def __call__(self, method, url, body, headers):
        assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 ")
        action = headers["x-amz-target"].split(".")[1]
        q = json.loads(body)

        def missing():
            raise _aws.HttpError(400, json.dumps({"__type": "ResourceNotFoundException"}).encode())

        if action == "CreateSecret":
            self.n += 1
            self.secrets[q["Name"]] = [{"id": f"v{self.n}", "value": q["SecretString"], "stages": ["AWSCURRENT"]}]
            self.kms[q["Name"]] = q.get("KmsKeyId")
            return 200, json.dumps({"VersionId": f"v{self.n}"}).encode()
        versions = self.secrets.get(q["SecretId"])
        if versions is None:
            missing()
        if action == "PutSecretValue":
            self.n += 1
            for v in versions:
                v["stages"] = [s for s in v["stages"] if s != "AWSPREVIOUS"]
                if "AWSCURRENT" in v["stages"]:
                    v["stages"] = ["AWSPREVIOUS" if s == "AWSCURRENT" else s for s in v["stages"]]
            versions.append({"id": f"v{self.n}", "value": q["SecretString"], "stages": ["AWSCURRENT"]})
            return 200, json.dumps({"VersionId": f"v{self.n}"}).encode()
        if action == "GetSecretValue":
            pick = [v for v in versions if (v["id"] == q["VersionId"] if "VersionId" in q else q["VersionStage"] in v["stages"])]
            if not pick:
                missing()
            return 200, json.dumps({"SecretString": pick[0]["value"], "VersionId": pick[0]["id"]}).encode()
        if action == "ListSecretVersionIds":
            return 200, json.dumps({"Versions": [{"VersionId": v["id"], "VersionStages": v["stages"]} for v in versions
                                                 if v["stages"]]}).encode()
        if action == "UpdateSecretVersionStage":
            for v in versions:
                if v["id"] == q["RemoveFromVersionId"]:
                    v["stages"] = [s for s in v["stages"] if s != q["VersionStage"]]
            return 200, b"{}"
        raise AssertionError(action)


class SecretsManagerTest(unittest.TestCase):
    def setUp(self):
        self.aws = PretendSecretsManager()
        self.store = AwsSecretsManager(http=Recorder(self.aws), environ=STATIC)

    def test_meets_the_key_store_interface(self):
        self.assertIsInstance(self.store, core.KeyStore)
        self.assertEqual(self.store.secret_id("support", "llm-gateway-key"), "onedoorai/support/llm-gateway-key")

    def test_a_new_secret_is_made_then_each_value_is_a_new_version(self):
        self.assertIsNone(self.store.read("support", "llm-gateway-key"))
        first = self.store.write("support", "sk-one")
        second = self.store.write("support", "sk-two")
        self.assertNotEqual(first, second)
        self.assertEqual(self.store.read("support", "llm-gateway-key"), "sk-two")

    def test_a_new_secret_uses_your_own_key_when_one_is_set(self):
        self.store.write("support", "sk-one")
        self.assertIsNone(self.aws.kms["onedoorai/support/llm-gateway-key"])
        own = AwsSecretsManager(http=Recorder(self.aws), environ={**STATIC, "KEY_STORE_KMS_KEY": "arn:aws:kms:eu-north-1:111122223333:key/k"})
        own.write("agents", "{}", secret="map")
        self.assertEqual(self.aws.kms["onedoorai/agents/map"], "arn:aws:kms:eu-north-1:111122223333:key/k")

    def test_a_deleted_key_loses_its_labels(self):
        self.store.write("support", "sk-one")
        self.store.write("support", "sk-two")
        gone = {hashlib.sha256(b"sk-one").hexdigest()}
        retired = self.store.retire("support", "llm-gateway-key", gone)
        self.assertEqual(len(retired), 1)
        old = [v for v in self.aws.secrets["onedoorai/support/llm-gateway-key"] if v["value"] == "sk-one"][0]
        self.assertEqual(old["stages"], [])
        self.assertEqual(self.store.read("support", "llm-gateway-key"), "sk-two")

    def test_a_deleted_key_nothing_replaced_is_covered_then_unlabelled(self):
        self.store.write("support", "sk-only")
        self.store.retire("support", "llm-gateway-key", {hashlib.sha256(b"sk-only").hexdigest()})
        self.assertIsNone(self.store.read("support", "llm-gateway-key"))
        versions = self.aws.secrets["onedoorai/support/llm-gateway-key"]
        self.assertEqual([v["stages"] for v in versions if v["value"] == "sk-only"], [[]])
        self.assertEqual([v["value"] for v in versions if "AWSCURRENT" in v["stages"]], [RETIRED])

    def test_names_are_plain(self):
        with self.assertRaises(ValueError):
            self.store.secret_id("../other", "llm-gateway-key")
        with self.assertRaises(ValueError):
            AwsSecretsManager(environ={"AWS_ACCESS_KEY_ID": "a", "AWS_SECRET_ACCESS_KEY": "b"})  # no region


class BedrockTest(unittest.TestCase):
    catalogue = {"models": {"eu.amazon.nova-micro-v1:0": {"provider": "bedrock", "locations": ["eu-north-1", "eu-west-1"],
                                                          "price": {"input": 0.046, "output": 0.184}, "timeout_seconds": 30},
                            "gemini-3.5-flash": {"locations": ["eu"]}}}

    def test_rows_in_failover_order_with_no_keys(self):
        b = Bedrock(self.catalogue)
        rows = b.deployments("support", "chat", "eu.amazon.nova-micro-v1:0", ["eu-north-1", "eu-west-1"])
        self.assertEqual([(r.model_name, r.order, r.litellm_params["aws_region_name"]) for r in rows],
                         [("support-chat", 1, "eu-north-1"), ("support-chat", 2, "eu-west-1")])
        self.assertEqual(rows[0].litellm_params["model"], "bedrock/converse/eu.amazon.nova-micro-v1:0")
        self.assertFalse(any("key" in k for r in rows for k in r.litellm_params))
        self.assertEqual(rows[0].model_info["location"], "eu-north-1")
        self.assertAlmostEqual(rows[0].litellm_params["input_cost_per_token"], 0.046e-6)

    def test_what_it_cannot_serve_is_refused_with_reasons(self):
        b = Bedrock(self.catalogue)
        self.assertEqual(b.check("eu.amazon.nova-micro-v1:0", ["eu-north-1"]), [])
        self.assertIn("not an AWS region", b.check("eu.amazon.nova-micro-v1:0", ["eu"])[0])
        self.assertIn("not offered in 'us-east-1'", b.check("eu.amazon.nova-micro-v1:0", ["us-east-1"])[0])
        self.assertIn("provider 'vertex'", b.check("gemini-3.5-flash", ["eu-north-1"])[0])
        self.assertIsInstance(b, core.ModelProvider)


def guardrail_answer(action, assessments=()):
    return lambda method, url, body, headers: (200, json.dumps({"action": action, "assessments": list(assessments)}).encode())


class BedrockGuardrailsTest(unittest.TestCase):
    def make(self, answer, **kw):
        self.http = Recorder(answer)
        env = dict(STATIC, BEDROCK_GUARDRAIL_ID="gr123", BEDROCK_GUARDRAIL_VERSION="2")
        return BedrockGuardrails(http=self.http, environ=env, **kw)

    def run_check(self, g, text="hello", direction="request", team="support"):
        return asyncio.run(core.guard(g, text, direction=direction, team=team))

    def test_nothing_acted_is_allowed_and_the_call_is_signed_for_bedrock(self):
        g = self.make(guardrail_answer("NONE"))
        v = self.run_check(g)
        self.assertTrue(v.allowed and v.complete)
        call = self.http.calls[0]
        self.assertEqual(call["url"], "https://bedrock-runtime.eu-north-1.amazonaws.com/guardrail/gr123/version/2/apply")
        self.assertEqual(json.loads(call["body"])["source"], "INPUT")
        self.assertIn("/eu-north-1/bedrock/aws4_request", call["headers"]["Authorization"])

    def test_an_answer_is_checked_as_output(self):
        g = self.make(guardrail_answer("NONE"))
        self.run_check(g, direction="response")
        self.assertEqual(json.loads(self.http.calls[0]["body"])["source"], "OUTPUT")

    def test_an_intervention_refuses_and_names_the_policies_never_the_words(self):
        assessments = [{"contentPolicy": {"filters": [{"type": "PROMPT_ATTACK", "action": "BLOCKED"}]},
                        "sensitiveInformationPolicy": {"piiEntities": [{"type": "EMAIL", "match": "a@example.com",
                                                                        "action": "ANONYMIZED"}]}}]
        g = self.make(guardrail_answer("GUARDRAIL_INTERVENED", assessments))
        v = self.run_check(g)
        self.assertFalse(v.allowed)
        self.assertEqual(v.filters, ("content.prompt_attack", "pii.email"))
        self.assertNotIn("a@example.com", core.refusal("bedrock-guardrails", v))

    def test_an_outage_refuses_as_unavailable(self):
        def down(*a):
            raise _aws.HttpError(503, b'{"message": "unavailable"}')

        v = self.run_check(self.make(down))
        self.assertFalse(v.allowed)
        self.assertTrue(v.unavailable)
        self.assertEqual(core.refusal_status(v), 503)

    def test_an_answer_without_an_action_does_not_count(self):
        v = self.run_check(self.make(lambda *a: (200, b"{}")))
        self.assertFalse(v.allowed or v.complete)

    def test_teams_may_have_their_own_guardrail(self):
        g = self.make(guardrail_answer("NONE"), teams={"research": "gr999:5"})
        self.run_check(g, team="research")
        self.assertIn("/guardrail/gr999/version/5/apply", self.http.calls[0]["url"])

    def test_the_judge_key_has_its_own_guardrail_and_no_other_key_does(self):
        g = self.make(guardrail_answer("NONE"), teams={"evals_judge": "grjudge:1", "support": "gr2:1"})
        self.assertTrue(g.keyed("evals_judge"))
        self.assertFalse(g.keyed("support"))  # a team's name is not a key
        self.assertFalse(g.keyed("evals_candidate"))
        self.assertFalse(g.keyed(None or ""))
        self.run_check(g, team="evals_judge")
        self.assertIn("/guardrail/grjudge/version/1/apply", self.http.calls[0]["url"])

    def test_a_draft_or_missing_guardrail_is_refused_at_start(self):
        with self.assertRaises(ValueError):
            BedrockGuardrails(environ=dict(STATIC, BEDROCK_GUARDRAIL_ID="gr1", BEDROCK_GUARDRAIL_VERSION="DRAFT"))
        with self.assertRaises(ValueError):
            BedrockGuardrails(environ=STATIC)

    def test_acted_reads_every_policy(self):
        self.assertEqual(acted({"assessments": [
            {"topicPolicy": {"topics": [{"name": "Advice", "action": "BLOCKED"}]},
             "wordPolicy": {"customWords": [{"match": "x", "action": "BLOCKED"}]},
             "sensitiveInformationPolicy": {"regexes": [{"name": "sortcode", "action": "BLOCKED"}]},
             "contextualGroundingPolicy": {"filters": [{"type": "GROUNDING", "action": "BLOCKED"}]}}]}),
            ("topic.Advice", "word", "regex.sortcode", "grounding"))


if __name__ == "__main__":
    unittest.main()
