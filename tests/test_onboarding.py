"""The onboarding template's governed evaluation: inert as shipped; the example, copied in as its comments say, follows
every settings rule and gives the gate what to test; every workflow calling the gateway's workflows uses the pinned
release and grants what the gate needs.
"""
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
ONBOARDING = ROOT / "onboarding"
EXAMPLE = ONBOARDING / "examples" / "evals"
TERRAFORM = os.environ.get("TERRAFORM") or shutil.which("terraform")

try:
    import yaml
except ImportError:
    yaml = None


def with_evals():
    """The onboarding settings with the example copied in, as catalogue-evals.yaml says."""
    d = Path(tempfile.mkdtemp()) / "settings"
    shutil.copytree(ONBOARDING / "settings", d)
    shutil.copy(EXAMPLE / "teams" / "evals.yaml", d / "teams" / "evals.yaml")
    shutil.copytree(EXAMPLE / "suites", d / "suites")
    cat = yaml.safe_load((d / "catalogue.yaml").read_text())
    cat["schema"] = 3
    cat["evals"] = yaml.safe_load((EXAMPLE / "catalogue-evals.yaml").read_text())["evals"]
    cat["models"]["gemini-3.8-flash"]["suites"] = ["baseline", "guardrail"]
    (d / "catalogue.yaml").write_text(yaml.safe_dump(cat, sort_keys=False))
    return d


@unittest.skipIf(yaml is None, "pyyaml is not installed")
class OnboardingTest(unittest.TestCase):
    def test_as_shipped_governed_evaluation_is_off(self):
        from onedoorai.gate.plan import Settings, subjects

        s = Settings.read(ONBOARDING / "settings")
        self.assertIsNone(s.evals)
        self.assertEqual(subjects(s, ["all"], tasks=["onedoorai/scorecard"]), [])
        self.assertFalse(any((ONBOARDING / "settings" / "teams").glob("evals.yaml")))

    def test_the_example_follows_every_rule(self):
        if not TERRAFORM:
            self.skipTest("terraform is not on the PATH")
        d = with_evals()
        tf = ROOT / "core" / "settings"
        subprocess.run([TERRAFORM, f"-chdir={tf}", "init", "-backend=false", "-input=false"], check=True, capture_output=True)
        r = subprocess.run([TERRAFORM, f"-chdir={tf}", "plan", "-input=false", "-no-color", f"-var=dir={d.as_posix()}",
                            f"-var=base_dir={(ONBOARDING / 'settings').as_posix()}"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Warning", r.stdout + r.stderr)

    def test_the_example_gives_the_gate_and_the_scorecard_their_subjects(self):
        from onedoorai.gate.plan import Settings, subjects

        s = Settings.read(with_evals())
        [card] = subjects(s, ["all#scheduled"], tasks=["onedoorai/scorecard"])  # what scorecard.yml asks on Mondays
        self.assertEqual((card.name, card.door_alias, card.role, card.summary_dir, card.trigger),
                         ("gemini-3.8-flash", "evals-fast", "retest", "", "scheduled"))
        self.assertEqual(card.entries[0]["args"], {"samples": "suites/scorecard-samples.yaml"})
        [full] = subjects(s, ["gemini-3.8-flash"])
        self.assertEqual([e["task"] for e in full.entries], ["suites/faq.py", "onedoorai/scorecard"])
        self.assertEqual(subjects(s, ["candidates"]), [])
        from onedoorai import evidence

        files = evidence.config(s.catalogue, "gemini-3.8-flash", eval_team_file=s.eval_team_file, folder=s.folder)["files"]
        self.assertEqual(sorted(files), ["suites/faq.py", "suites/scorecard-samples.yaml"])  # in the configuration
        try:
            from onedoorai.inspect.scorecard import read_samples
        except ImportError:  # without onedoorai[inspect]
            return
        self.assertEqual(len(read_samples(EXAMPLE / "suites" / "scorecard-samples.yaml")), 3)

    def test_every_workflow_uses_the_pinned_release_and_grants_what_the_gate_needs(self):
        pinned = (ONBOARDING / "GATEWAY_VERSION").read_text().strip()
        callers = {}
        for f in sorted((ONBOARDING / ".github" / "workflows").glob("*.yml")):
            w = yaml.safe_load(f.read_text())
            for name, job in (w.get("jobs") or {}).items():
                uses = job.get("uses", "")
                if uses.startswith("fluxorsoft/onedoorai/.github/workflows/"):
                    self.assertTrue(uses.endswith("@" + pinned), f"{f.name}: {uses}")
                    self.assertEqual(job["with"]["version"], pinned, f.name)
                    callers[f"{f.name}:{name}"] = uses.split("/")[-1].split("@")[0]
                    if "gate.yml" in uses:
                        perms = job.get("permissions") or {}
                        for p in ("contents", "pull-requests", "issues", "id-token"):
                            self.assertEqual(perms.get(p), "write", f"{f.name}:{name} {p}")
        self.assertEqual(callers, {"deploy.yml:gateway": "deploy.yml", "deploy.yml:gateway-aws": "deploy-aws.yml", "deploy.yml:gateway-azure": "deploy-azure.yml", "evals.yml:gate": "gate.yml",
                                   "model-watch.yml:gate": "gate.yml", "scorecard.yml:scorecard": "gate.yml"})
        evals = yaml.safe_load((ONBOARDING / ".github" / "workflows" / "evals.yml").read_text())
        self.assertEqual(evals[True]["workflow_run"]["workflows"], ["deploy"])  # after the settings deploy
        self.assertEqual(evals["jobs"]["gate"]["if"], "needs.check.outputs.on == 'true'")  # inert without an evals block
        card = yaml.safe_load((ONBOARDING / ".github" / "workflows" / "scorecard.yml").read_text())
        self.assertEqual((card["jobs"]["scorecard"]["with"]["tasks"], card["jobs"]["scorecard"]["with"]["pull_request"]),
                         ("onedoorai/scorecard", False))
        # founder, 2026-11-30: the Monday run's trigger is scheduled (by hand: manual_revalidation)
        self.assertEqual(card["jobs"]["scorecard"]["with"]["aliases"],
                         "${{ github.event_name == 'schedule' && 'all#scheduled' || 'all#manual_revalidation' }}")

    def test_the_gates_workflow_takes_what_the_callers_give(self):
        gate = yaml.safe_load((ROOT / ".github" / "workflows" / "gate.yml").read_text())
        inputs = gate[True]["workflow_call"]["inputs"]
        for f in ("evals.yml", "scorecard.yml", "model-watch.yml"):
            w = yaml.safe_load((ONBOARDING / ".github" / "workflows" / f).read_text())
            for job in w["jobs"].values():
                if "gate.yml" in job.get("uses", ""):
                    self.assertFalse(set(job["with"]) - set(inputs), f)
        self.assertEqual(set(gate[True]["workflow_call"]["outputs"]), {"run_id", "code"})
        self.assertEqual(gate["permissions"]["issues"], "write")


if __name__ == "__main__":
    unittest.main(verbosity=2)
