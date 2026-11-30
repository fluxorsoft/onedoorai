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
MODEL_DIGEST = "sha256:6927d0cf17b45e5bc75c4cb6ccae5413d5ad91dd26a48acdd366e230bbb4e5c2"
TEAM_DIGEST = "sha256:b410b1a9cecab5560c7c2fa3547aa0aeac3a2458cd634d5669e431fd7291c116"


class TerraformJsonTest(unittest.TestCase):
    def test_written_as_terraform_writes_it(self):
        self.assertEqual(evidence.terraform_json({"b": [1.0, 0.8, 15, 1e-7, True, None], "a": "x<y&z é"}),
                         '{"a":"x\\u003cy\\u0026z é","b":[1,0.8,15,0.0000001,true,null]}')


@unittest.skipIf(yaml is None, "pyyaml is not installed")
class DigestTest(unittest.TestCase):
    def setUp(self):
        self.catalogue = yaml.safe_load((DATA / "catalogue.yaml").read_text())
        self.support = yaml.safe_load((DATA / "teams" / "support.yaml").read_text())

    def test_the_same_digests_as_the_settings_rules(self):
        self.assertEqual(evidence.suite_digest(self.catalogue, "gemini-3.5-flash"), MODEL_DIGEST)
        self.assertEqual(evidence.suite_digest(self.catalogue, team_file=self.support, alias="chat"), TEAM_DIGEST)

    def test_a_changed_threshold_changes_the_digest(self):
        self.catalogue["evals"]["suites"]["platform-baseline"][0]["thresholds"]["choice"] = 0.7
        self.assertNotEqual(evidence.suite_digest(self.catalogue, "gemini-3.5-flash"), MODEL_DIGEST)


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
