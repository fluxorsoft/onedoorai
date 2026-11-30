"""The evidence summary, the evaluation configuration's digest and the states: the same values as the settings rules
(core/settings, Terraform)."""
import json
import sys
import tempfile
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
MODEL_DIGEST = "sha256:d75bada8238a6dd20381d9e23196df135243a40c5eba1f76d78225694cad272c"
TEAM_DIGEST = "sha256:731a40a06f5837ec155197bf1acbab0df442b83399c7254478672e191582fc90"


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

    def digests(self, folder=DATA):
        return (evidence.suite_digest(self.catalogue, "gemini-3.5-flash", eval_team_file=self.evals, folder=folder),
                evidence.suite_digest(self.catalogue, team_file=self.support, alias="chat", eval_team_file=self.evals, folder=folder))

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

    def test_the_provider_model_the_guardrail_and_the_task_files_are_in_the_configuration(self):
        self.catalogue["models"]["gemini-3.5-flash"]["provider"] = "vertex"  # the default, written out: the same
        self.assertEqual(self.digests()[0], MODEL_DIGEST)
        self.catalogue["models"]["gemini-3.5-flash"]["provider"] = "other"
        self.assertNotEqual(self.digests()[0], MODEL_DIGEST)
        self.catalogue["models"]["gemini-3.5-flash"].pop("provider")
        self.evals["safety"] = "strict"
        self.assertNotEqual(self.digests(), (MODEL_DIGEST, TEAM_DIGEST))
        self.evals.pop("safety")
        folder = Path(tempfile.mkdtemp())
        (folder / "suites").mkdir()
        (folder / "suites" / "faq.py").write_text("one")
        a = self.digests(folder)[0]
        (folder / "suites" / "faq.py").write_text("two")  # the task file changed: another configuration
        b = self.digests(folder)[0]
        self.assertNotEqual(a, b)
        self.assertNotEqual(a, MODEL_DIGEST)

    def test_a_team_suite_on_another_model_is_the_configuration_after_the_move(self):
        moved = json.loads(json.dumps(self.support))
        moved["models"]["chat"]["model"] = "gemini-3.8-flash"
        self.assertEqual(evidence.suite_digest(self.catalogue, team_file=self.support, alias="chat", eval_team_file=self.evals,
                                               folder=DATA, on_model="gemini-3.8-flash"),
                         evidence.suite_digest(self.catalogue, team_file=moved, alias="chat", eval_team_file=self.evals, folder=DATA))


def make(status="passed", digest="sha256:1", model="m", when="2026-12-01T10:00:00+00:00", **kw):
    kw.setdefault("failure_category", "quality_threshold" if status == "failed" else None)
    return evidence.summary(subject=model, evaluation_type="qualification", trigger="new_model", run_id="r", status=status,
                            why=None if status in evidence.VERDICTS else "what happened", model=model,
                            provider_model=f"vertex/{model}", judge={"alias": "evals-judge", "model": "j"}, digest=digest,
                            previous_summary=None, evidence="gs://b/e.json", evidence_sha256="0", logs=[], when=when,
                            gateway_version="1.1.3", **kw)


def found(*values):
    return [(f"evidence/m/2026120{i}T100000Z.json", v, "0") for i, v in enumerate(values, 1)]


class SummaryTest(unittest.TestCase):
    def test_only_a_pass_for_this_model_and_configuration_approves(self):
        s = make()
        self.assertTrue(evidence.approves(found(s), "m", "sha256:1"))
        self.assertFalse(evidence.approves(found(s), "m", "sha256:2"))  # the configuration changed since
        self.assertFalse(evidence.approves(found(s), "other", "sha256:1"))

    def test_failed_error_incomplete_and_cancelled_never_approve(self):
        for st in ("failed", "error", "incomplete", "cancelled"):
            self.assertFalse(evidence.approves(found(make(st)), "m", "sha256:1"), st)

    def test_a_problem_with_the_run_is_never_a_quality_failure(self):
        # an error after a pass leaves it approved; only a failed verdict rejects
        self.assertEqual(evidence.state(found(make(), make("error"), make("incomplete")), "m", "sha256:1"), "approved")
        self.assertEqual(evidence.state(found(make(), make("failed")), "m", "sha256:1"), "rejected")
        self.assertEqual(evidence.state(found(make("failed"), make()), "m", "sha256:1"), "approved")
        with self.assertRaises(ValueError):
            make("error", failure_category="quality_threshold")
        with self.assertRaises(ValueError):
            make("failed", failure_category=None)

    def test_the_states(self):
        self.assertEqual(evidence.state([], "m", "sha256:1"), "pending")
        self.assertEqual(evidence.state(found(make()), "m", "sha256:2"), "stale")  # passed for an older configuration
        self.assertEqual(evidence.state(found(make(), make("failed", digest="sha256:2")), "m", "sha256:2"), "rejected")
        self.assertEqual(evidence.state(found(make(), make(digest="sha256:2")), "m", "sha256:2"), "approved")
        self.assertEqual(evidence.state(found(make()), "m", "sha256:1", candidate=True), "pending")
        self.assertEqual(evidence.state(found(make("failed")), "m", "sha256:1", candidate=True), "rejected")
        self.assertEqual(evidence.state([], "m", "sha256:1", needs_evidence=False), "approved")

    def test_the_trigger_says_what_changed_since_the_last_pass(self):
        j = {"alias": "evals-judge", "model": "j"}
        self.assertEqual(evidence.trigger_for([], "m", "d", j, "vertex/m"), "new_model")
        self.assertEqual(evidence.trigger_for(found(make()), "m", "sha256:1", j, "vertex/m"), "manual_revalidation")
        self.assertEqual(evidence.trigger_for(found(make()), "m", "sha256:2", {**j, "model": "k"}, "vertex/m"), "judge_changed")
        self.assertEqual(evidence.trigger_for(found(make()), "m", "sha256:2", j, "other/m"), "model_version_changed")
        self.assertEqual(evidence.trigger_for(found(make()), "m", "sha256:2", j, "vertex/m"), "suite_changed")
        self.assertEqual(evidence.trigger_for(found(make()), "n", "sha256:2", j, "vertex/n"), "model_version_changed")

    def test_scheduled_is_a_trigger_the_caller_gives(self):
        # founder, 2026-11-30: the scheduled scorecard says scheduled, not manual_revalidation; never derived
        self.assertIn("scheduled", evidence.TRIGGERS)
        s = evidence.summary(subject="m", evaluation_type="retest", trigger="scheduled", run_id="r", status="passed",
                             model="m", provider_model="vertex/m", judge=None, digest="sha256:1", previous_summary=None,
                             evidence="gs://b/e.json", evidence_sha256="0", logs=[], when="2026-12-07T09:00:00+00:00",
                             gateway_version="1.1.3")
        self.assertTrue(evidence.is_summary(s))
        with self.assertRaises(ValueError):
            evidence.summary(**{**{k: s[k] for k in ("subject", "evaluation_type", "run_id", "status", "model", "provider_model",
                                                     "judge", "previous_summary", "evidence", "evidence_sha256", "logs", "when",
                                                     "gateway_version")}, "digest": "sha256:1", "trigger": "weekly"})

    def test_summaries_are_read_oldest_first_and_named_by_their_time(self):
        d = Path(tempfile.mkdtemp())
        (d / "evidence" / "m").mkdir(parents=True)
        for name in ("20261202T100000Z.json", "20261201T100000Z.json", "notes.json"):
            (d / "evidence" / "m" / name).write_text(json.dumps(make()))
        got = evidence.summaries(d, "evidence/m")
        self.assertEqual([p for p, _, _ in got], ["evidence/m/20261201T100000Z.json", "evidence/m/20261202T100000Z.json"])
        self.assertEqual(evidence.previous(got)["path"], "evidence/m/20261202T100000Z.json")
        self.assertEqual(evidence.summary_name("2026-12-15T10:00:00+00:00"), "20261215T100000Z.json")


if __name__ == "__main__":
    unittest.main(verbosity=2)
