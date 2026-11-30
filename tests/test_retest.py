"""The retirement re-test (onedoorai retest): which models are due, the bot PR's edits, and the issue comment; with fakes
(no door, no GitHub). The edited settings are also planned against the settings rules when terraform is on the PATH.
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    import yaml  # noqa: F401
except ImportError:
    yaml = None

TERRAFORM = os.environ.get("TERRAFORM") or shutil.which("terraform")
DATA = ROOT / "core" / "settings" / "testdata" / "evals"
SOON = datetime.date(2098, 12, 15)  # 17 days before the test data's review_by dates


def folder():
    """A retiring model whose replacement no team uses yet, and a team with its own suite on the old model."""
    d = Path(tempfile.mkdtemp())
    (d / "teams").mkdir()
    (d / "catalogue.yaml").write_text('''schema: 3
key_maker: litellm
models:
  gemini-3.5-flash:
    locations: [eu]
    review_by: "2099-01-01"
    status: retiring
    replaced_by: gemini-3.8-flash
    suites: [baseline]
    price: {input: 0.30, output: 2.50}
  # the replacement: listed, used by nobody, never evaluated
  gemini-3.8-flash: {locations: [eu, global], review_by: "2099-06-01"}
  gemini-3.1-flash-lite: {locations: [eu], review_by: "2099-06-01"}
residency:
  eu: {locations: [eu]}
limits: {max_monthly_usd: 100, max_key_days: 90}
evals:
  team: evals
  judge: judge
  suites:
    baseline:
      - {task: inspect_evals/arc_easy, limit: 15, thresholds: {choice: 0.8, model_graded_qa: 0.8}}
''')
    (d / "teams" / "evals.yaml").write_text('''owner: ai-safety@example.com
project: evals-project-id
residency: eu
models:
  judge: {model: gemini-3.1-flash-lite, locations: [eu]}
budget_monthly_usd: 50
limits: {rpm: 120, tpm: 400000}
keys: [1]
key_days: 30
app_service_account: llm-evals
eval_keys:
  candidate: {models: "*candidates", budget_usd: 20}
  retest: {models: "*approved", budget_usd: 5}
  judge: {models: [judge], budget_usd: 10}
''')
    (d / "teams" / "support.yaml").write_text('''owner: support-leads@example.com
project: support-project-id
residency: eu
models:
  chat:
    model: gemini-3.5-flash
    locations: [eu]
    suite:
      - {task: inspect_evals/arc_easy, limit: 5, thresholds: {choice: 0.9, model_graded_qa: 0.9}}
budget_monthly_usd: 10
limits: {rpm: 60, tpm: 100000}
keys: [1]
key_days: 30
app_service_account: llm-app
''')
    # the team's own suite passed on the old model (its evidence, as the gate writes it)
    from onedoorai import evidence
    from onedoorai.gate.plan import Settings

    s = Settings.read(d)
    digest = s.digest(team="support", alias="chat")
    summary = evidence.summary(subject="support/chat", evaluation_type="qualification", trigger="new_model", run_id="r0",
                               status="passed", model="gemini-3.5-flash", provider_model="vertex/gemini-3.5-flash",
                               judge=evidence.judge(s.catalogue, s.eval_team_file), digest=digest, previous_summary=None,
                               evidence="gs://your-evidence-bucket/e.json", evidence_sha256="0" * 64, logs=[],
                               when="2098-06-01T10:00:00+00:00", gateway_version="1.1.3")
    f = d / "evidence" / "teams" / "support" / "chat" / "20980601T100000Z.json"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps(summary, indent=2))
    return d


@unittest.skipIf(yaml is None, "pyyaml is not installed")
class RetestTest(unittest.TestCase):
    def settings(self, d):
        from onedoorai.gate.plan import Settings

        return Settings.read(d)

    def test_off_unless_replaced_by_is_set(self):
        from onedoorai import retire

        s = self.settings(folder())
        s.catalogue["models"]["gemini-3.5-flash"].pop("replaced_by")
        self.assertEqual(retire.plan(s, SOON), [])
        self.assertEqual(retire.plan(self.settings(ROOT / "settings" / "example"), SOON), [])  # no evals block
        self.assertEqual(retire.plan(self.settings(folder()), datetime.date(2098, 1, 1)), [])  # not yet in its window

    def test_the_replacement_is_proposed_as_a_candidate_then_tested_with_each_teams_suite(self):
        from onedoorai import retire

        d = folder()
        [item] = retire.plan(self.settings(d), SOON)
        self.assertEqual((item["state"], item["teams"], item["days_left"]), ("propose", ["support/chat"], 17))
        self.assertEqual(item["edits"]["status"], "candidate")
        self.assertEqual(item["edits"]["suites"], ["baseline"])
        self.assertEqual(item["edits"]["alias"], {"name": "r-gemini-3-8-flash", "model": "gemini-3.8-flash", "locations": ["eu"]})
        changes = retire.propose(self.settings(d), [item], write=True)
        self.assertEqual([c["file"] for c in changes], ["catalogue.yaml", "teams/evals.yaml"])
        text = (d / "catalogue.yaml").read_text()
        self.assertIn("gemini-3.8-flash: {status: candidate, suites: [baseline], locations: [eu, global]", text)
        self.assertIn("# the replacement: listed, used by nobody, never evaluated", text)  # comments kept
        self.assertIn("  r-gemini-3-8-flash: {model: gemini-3.8-flash, locations: [eu]}", (d / "teams" / "evals.yaml").read_text())
        if TERRAFORM:  # the bot PR's settings follow every rule
            tf = ROOT / "core" / "settings"
            subprocess.run([TERRAFORM, f"-chdir={tf}", "init", "-backend=false", "-input=false"], check=True, capture_output=True)
            r = subprocess.run([TERRAFORM, f"-chdir={tf}", "plan", "-input=false", "-no-color", f"-var=dir={d.as_posix()}"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # merged and deployed: ready; the replacement's suites and the team's own suite on it, with the candidate key
        [item] = retire.plan(self.settings(d), SOON)
        self.assertEqual(item["state"], "ready")
        self.assertEqual(item["subjects"], ["gemini-3.8-flash", "support/chat:gemini-3.8-flash"])
        self.assertTrue(item["marker"].startswith("<!-- onedoorai-retest gemini-3.5-flash gemini-3.8-flash "))
        from onedoorai.gate.plan import subjects

        found = subjects(self.settings(d), item["subjects"])
        self.assertEqual([(x.role, x.door_alias, x.trigger) for x in found],
                         [("candidate", "evals-r-gemini-3-8-flash", "new_model"),
                          ("candidate", "evals-r-gemini-3-8-flash", "model_version_changed")])  # the team moves model
        self.assertEqual(found[1].summary_dir, "evidence/teams/support/chat")

    def test_an_approved_replacement_in_use_gets_only_an_eval_alias_and_the_retest_key(self):
        from onedoorai import retire

        s = self.settings(DATA)  # gemini-2.5-flash retiring -> gemini-3.5-flash, approved and used by support/chat
        [item] = retire.plan(s, SOON)
        self.assertEqual((item["state"], item["edits"], item["subjects"]), ("ready", {}, ["gemini-3.5-flash"]))
        s.teams["evals"]["models"].pop("fast")
        [item] = retire.plan(s, SOON)
        self.assertEqual(item["state"], "propose")
        self.assertNotIn("status", item["edits"])  # in use: never made a candidate
        self.assertEqual(item["edits"]["alias"]["name"], "r-gemini-3-5-flash")

    def test_block_style_entries_are_edited_too(self):
        from onedoorai import retire

        text = "models:\n  old:\n    review_by: x\n  new:\n    locations: [eu]\n"
        self.assertEqual(retire.edit_catalogue(text, "new", "candidate", ["a", "b"]).splitlines()[3:6],
                         ["  new:", "    status: candidate                # the replacement of a retiring model, to be tested (onedoorai retest)",
                          "    suites: [a, b]"])

    def test_the_issue_comment_has_each_status_the_cost_per_thousand_samples_and_the_evidence(self):
        from onedoorai import retire

        d = folder()
        retire.propose(self.settings(d), retire.plan(self.settings(d), SOON), write=True)
        s = self.settings(d)
        [item] = retire.plan(s, SOON)
        runs = [{"subject": "gemini-3.8-flash", "status": "passed", "failure_category": None, "evaluation_type": "qualification",
                 "trigger": "new_model", "cost_usd": {"candidate": 0.02, "judge": 0.03}, "tokens": {"candidate": {"input": 20000, "output": 2000}},
                 "runs": [{"samples": 15}], "evidence_uri": "gs://your-evidence-bucket/evidence/gemini-3.8-flash/r1/evidence.json"},
                {"subject": "support/chat:gemini-3.8-flash", "status": "failed", "failure_category": "quality_threshold",
                 "evaluation_type": "qualification", "trigger": "new_model", "cost_usd": {"candidate": 0.005},
                 "tokens": {"candidate": {"input": 5000, "output": 500}}, "runs": [{"samples": 5}],
                 "evidence_uri": "gs://your-evidence-bucket/evidence/support-chat-on-gemini-3.8-flash/r1/evidence.json"}]
        text = retire.report(s, item, runs)
        self.assertIn("| gemini-3.8-flash | **passed** | qualification | new_model | 1.3333 |", text)
        self.assertIn("**failed (quality_threshold)**", text)
        self.assertIn("`gemini-3.8-flash`: 1.25 USD per 1,000 samples", text)  # 0.025 for 20 samples
        # the old model, estimated: 25,000 input and 2,500 output tokens at 0.30 and 2.50 per million, for 20 samples
        self.assertIn("`gemini-3.5-flash`: 0.6875 USD per 1,000 samples (estimate: the same calls at its catalogue price)", text)
        self.assertIn(item["marker"], text)
        old = {"cost_usd": {"candidate": 0.01}, "runs": [{"samples": 10}]}
        self.assertIn("`gemini-3.5-flash`: 1.0 USD per 1,000 samples (from its last evidence)", retire.report(s, item, runs, old))

    def test_the_command_line(self):
        from onedoorai.cli import main
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["retest", "plan", "--settings", str(DATA), "--days", "100000"]), 0)
        self.assertEqual(json.loads(out.getvalue().splitlines()[0])["replaced_by"], "gemini-3.5-flash")


if __name__ == "__main__":
    unittest.main(verbosity=2)
