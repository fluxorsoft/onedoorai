"""The evidence summary and the suite digest: the same values as the settings rules (core/settings, Terraform)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from onedoorai import evidence  # noqa: E402

try:
    import yaml
except ImportError:
    yaml = None

DATA = Path(__file__).resolve().parents[1] / "core" / "settings" / "testdata" / "evals"
# core/settings/settings.tftest.hcl asserts the same two digests from Terraform
MODEL_DIGEST = "sha256:d94a1263686416fca0ab4dd28258fa49d65c8f665b25bc156d82f531047be4fa"
TEAM_DIGEST = "sha256:d1a12c27c5e4b876f841e537861c806c2a7ba445a657fc588938ba30e85a76f6"


class TerraformJsonTest(unittest.TestCase):
    def test_written_as_terraform_writes_it(self):
        self.assertEqual(evidence.terraform_json({"b": [1.0, 0.8, 15, 1e-7, True, None], "a": "x<y&z é"}),
                         '{"a":"x\\u003cy\\u0026z é","b":[1,0.8,15,0.0000001,true,null]}')


@unittest.skipIf(yaml is None, "pyyaml is not installed")
class DigestTest(unittest.TestCase):
    def setUp(self):
        self.catalogue = yaml.safe_load((DATA / "catalogue.yaml").read_text())
        self.support = yaml.safe_load((DATA / "teams" / "support.yaml").read_text())
        self.evals = yaml.safe_load((DATA / "teams" / "evals.yaml").read_text())

    def digests(self):
        return (evidence.suite_digest(self.catalogue, "gemini-3.5-flash", eval_team_file=self.evals),
                evidence.suite_digest(self.catalogue, team_file=self.support, alias="chat", eval_team_file=self.evals))

    def test_the_same_digests_as_the_settings_rules(self):
        self.assertEqual(self.digests(), (MODEL_DIGEST, TEAM_DIGEST))
        self.assertEqual(evidence.judge(self.catalogue, self.evals), {"alias": "evals-judge", "model": "gemini-3.1-flash-lite"})

    def test_a_changed_threshold_changes_the_digest(self):
        self.catalogue["evals"]["suites"]["platform-baseline"][0]["thresholds"]["choice"] = 0.7
        self.assertNotEqual(self.digests()[0], MODEL_DIGEST)

    def test_a_changed_judge_makes_the_evidence_stale(self):
        # founder, 2026-11-30: the digest covers the judge alias and the model it uses
        self.evals["models"]["judge"]["model"] = "gemini-3.5-flash"
        self.assertNotIn(self.digests()[0], (MODEL_DIGEST,))
        self.assertNotIn(self.digests()[1], (TEAM_DIGEST,))
        self.evals["models"]["judge"]["model"] = "gemini-3.1-flash-lite"
        self.catalogue["evals"]["judge"] = "judge2"
        self.evals["models"]["judge2"] = self.evals["models"]["judge"]
        self.assertNotEqual(self.digests(), (MODEL_DIGEST, TEAM_DIGEST))


class SummaryTest(unittest.TestCase):
    def test_only_a_pass_for_this_model_and_digest_approves(self):
        s = evidence.summary(subject="m", model="m", digest="sha256:1", verdict="pass", evidence="gs://b/e.json",
                             evidence_sha256="0", logs=[], when="2026-12-01T10:00:00+00:00", gateway_version="1.1.3")
        self.assertTrue(evidence.approves(s, "m", "sha256:1"))
        self.assertFalse(evidence.approves(s, "m", "sha256:2"))  # the suites changed since
        self.assertFalse(evidence.approves(s, "other", "sha256:1"))
        self.assertFalse(evidence.approves({**s, "verdict": "fail"}, "m", "sha256:1"))
        with self.assertRaises(ValueError):
            evidence.summary(subject="m", model="m", digest="d", verdict="maybe", evidence="", evidence_sha256="",
                             logs=[], when="", gateway_version="")


if __name__ == "__main__":
    unittest.main(verbosity=2)
