"""onedoorai gate: the plan from the settings, the run through a pretend door, the evidence store, the summaries, the bot
pull request, and the two-step approval end to end against the settings rules (Terraform).

The run tests need the package installed with its extra (Inspect names the plug-in's hook after the installed package):
  pip install "dist/onedoorai-*.whl[inspect]" openai pyyaml && python -m unittest tests.test_gate
The two-step test also needs terraform on the PATH (or TERRAFORM). Each part is skipped without what it needs.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "src"))  # last: an installed onedoorai comes first (the hook's name depends on it)
sys.path.append(str(Path(__file__).resolve().parent))

try:
    import yaml
except ImportError:
    yaml = None
try:
    import inspect_ai  # noqa: F401
except ImportError:
    inspect_ai = None

from onedoorai.gate import plan as gplan  # noqa: E402
from onedoorai.gate import pr as gpr  # noqa: E402

TERRAFORM = os.environ.get("TERRAFORM") or shutil.which("terraform")
DATA = ROOT / "core" / "settings" / "testdata" / "evals"
KEYS = {"candidate": "sk-pretend-candidate-0001", "judge": "sk-pretend-judge-0002"}


# ---- a pretend door -------------------------------------------------------------------------------------------------
class Door(BaseHTTPRequestHandler):
    calls = []                 # (model, key, X-Task-Id)
    judge_says = "GRADE: C"
    broken = False

    def do_GET(self):
        self.answer(404, {"error": "not found"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        model = body.get("model", "")
        Door.calls.append((model, self.headers.get("Authorization", "")[7:], self.headers.get("X-Task-Id")))
        if Door.broken and model != "evals-judge":
            return self.answer(400, {"error": {"message": "Content blocked by model-armor (model-armor: sdp)"}})
        text = Door.judge_says if model == "evals-judge" else "Paris"
        usage = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}
        if not body.get("stream"):
            return self.answer(200, {"id": "c1", "object": "chat.completion", "created": 1, "model": model, "usage": usage,
                                     "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}]})
        chunk = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": model}
        events = [{**chunk, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]},
                  {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}, {**chunk, "choices": [], "usage": usage}]
        data = "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode() + b"data: [DONE]\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def answer(self, code, value):
        data = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


TASK = '''from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.scorer import includes, model_graded_qa
from inspect_ai.solver import generate


@task
def capitals():
    return Task(dataset=[Sample(input=f"Capital of France? ({i})", target="Paris", id=f"q{i}") for i in range(3)],
                solver=[generate()], scorer=[model_graded_qa(model_role="grader"), includes()])
'''


def settings_folder(status="candidate", judge_model="gemini-3.1-flash-lite"):
    """Governed evaluation settings with a task file of their own: a candidate, its eval alias, the judge."""
    d = Path(tempfile.mkdtemp())
    (d / "teams").mkdir()
    (d / "suites").mkdir()
    (d / "suites" / "capitals.py").write_text(TASK)
    (d / "catalogue.yaml").write_text(f"""schema: 3
key_maker: litellm
models:
  gemini-3.8-flash:
    locations: [eu]
    review_by: "2099-01-01"
    status: {status}
    suites: [baseline]
    price: {{input: 0.30, output: 2.50}}
  gemini-3.1-flash-lite: {{locations: [eu], review_by: "2099-01-01"}}
residency:
  eu: {{locations: [eu]}}
limits: {{max_monthly_usd: 100, max_key_days: 90}}
evals:
  team: evals
  judge: judge
  suites:
    baseline:
      - {{task: suites/capitals.py, thresholds: {{model_graded_qa: 0.8, includes: 1.0}}}}
""")
    (d / "teams" / "evals.yaml").write_text(f"""owner: ai-safety@example.com
project: evals-project-id
residency: eu
models:
  next: {{model: gemini-3.8-flash, locations: [eu]}}
  judge: {{model: {judge_model}, locations: [eu]}}
budget_monthly_usd: 50
limits: {{rpm: 120, tpm: 400000}}
keys: [1]
key_days: 30
app_service_account: llm-evals
eval_keys:
  candidate: {{models: "*candidates", budget_usd: 20}}
  judge: {{models: [judge], budget_usd: 10}}
""")
    return d


# ---- the plan -------------------------------------------------------------------------------------------------------
@unittest.skipIf(yaml is None, "pyyaml is not installed")
class PlanTest(unittest.TestCase):
    def setUp(self):
        self.s = gplan.Settings.read(DATA)

    def test_candidates_run_through_the_eval_alias_with_the_settings_digest(self):
        [subject] = gplan.subjects(self.s, ["candidates"])
        self.assertEqual((subject.name, subject.model, subject.door_alias), ("gemini-3.8-flash", "gemini-3.8-flash", "evals-next"))
        self.assertEqual([e["task"] for e in subject.entries], ["inspect_evals/arc_easy", "suites/faq.py"])
        self.assertEqual(subject.summary_path, "evidence/gemini-3.8-flash.json")
        self.assertEqual(self.s.judge(), ("evals-judge", "gemini-3.1-flash-lite"))

    def test_from_a_diff_only_what_changed(self):
        same = gplan.Settings.read(DATA)
        self.assertEqual([x.name for x in gplan.subjects(self.s, None, same)], ["gemini-3.8-flash"])
        same.catalogue["evals"]["suites"]["platform-baseline"][0]["thresholds"]["choice"] = 0.7  # the threshold went up
        found = gplan.subjects(self.s, None, same)
        self.assertEqual([x.name for x in found], ["gemini-3.8-flash", "gemini-3.5-flash"])
        # an approved model needs an eval alias the candidate key calls to be tested again: reported, the others still run
        self.assertEqual(found[0].reasons, [])
        self.assertIn("no eval team model on 'gemini-3.5-flash'", found[1].reasons[0])
        before = gplan.Settings.read(DATA)
        before.teams["support"]["models"]["chat"]["model"] = "gemini-2.5-flash"  # the team moved its alias
        self.assertIn("support/chat", [x.name for x in gplan.subjects(self.s, None, before)])

    def test_a_subject_with_no_eval_alias_cannot_be_gated(self):
        # support/chat is on gemini-3.5-flash, which no eval alias that the candidate key calls is on
        with self.assertRaisesRegex(gplan.PlanError, "no eval team model on 'gemini-3.5-flash'"):
            gplan.subjects(self.s, ["support/chat"])

    def test_the_list_mode_needs_no_keys_and_no_door(self):
        from onedoorai.gate.cli import main

        self.assertEqual(main(["--settings", str(DATA), "--list"]), 0)

    def test_settings_without_governed_evaluation_have_nothing_to_gate(self):
        from onedoorai.gate.cli import main

        example = ROOT / "settings" / "example"
        self.assertEqual(gplan.subjects(gplan.Settings.read(example), ["candidates"]), [])
        self.assertEqual(main(["--settings", str(example)]), 0)  # nothing to test: no keys, no door needed
        with self.assertRaises(gplan.PlanError):
            gplan.subjects(gplan.Settings.read(example), ["gemini-3.5-flash"])


# ---- the bot pull request -------------------------------------------------------------------------------------------
class PullRequestTest(unittest.TestCase):
    def summary(self, verdict="pass"):
        return {"format": 1, "subject": "gemini-3.8-flash", "model": "gemini-3.8-flash", "suite_digest": "sha256:" + "a" * 64,
                "verdict": verdict, "evidence": "gs://your-evidence-bucket/evidence/gemini-3.8-flash/r1/evidence.json",
                "evidence_sha256": "0", "logs": [], "when": "2026-12-15T10:00:00+00:00", "gateway_version": "1.1.3"}

    def test_the_summaries_are_committed_on_a_branch_and_a_pr_is_opened_with_the_workflow_token(self):
        src, repo = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        f = src / "gemini-3.8-flash" / "r1" / "summary" / "evidence" / "gemini-3.8-flash.json"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps(self.summary()))
        ran = []
        done = gpr.open_pr(src, settings="settings", run_id="r1", repo=repo, run=lambda c: ran.append(c) or "")
        self.assertEqual(ran[0], ["git", "checkout", "-b", "evals/r1"])
        self.assertIn(["git", "add", "settings/evidence/gemini-3.8-flash.json"], ran)
        self.assertEqual(ran[-2], ["git", "push", "origin", "evals/r1"])
        self.assertEqual(ran[-1][:3], ["gh", "pr", "create"])
        self.assertIn("**pass**", ran[-1][-1])
        self.assertIn(["write", "settings/evidence/gemini-3.8-flash.json"], done)
        written = json.loads((repo / "settings" / "evidence" / "gemini-3.8-flash.json").read_text())
        self.assertEqual(written, self.summary())  # copied as the gate wrote it: nothing invented
        commit = [c for c in ran if "commit" in c][0]
        self.assertIn("user.name=github-actions[bot]", commit)

    def test_anything_that_is_not_a_summary_is_refused(self):
        src = Path(tempfile.mkdtemp())
        f = src / "x" / "summary" / "evidence" / "m.json"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({**self.summary(), "verdict": "maybe"}))
        with self.assertRaises(ValueError):
            gpr.collect(src)
        f.write_text(json.dumps(self.summary()))
        g = src / "y" / "summary" / "catalogue.yaml.json"
        g.parent.mkdir(parents=True)
        g.write_text(json.dumps(self.summary()))
        with self.assertRaisesRegex(ValueError, "goes under evidence/"):
            gpr.collect(src)


# ---- the run, through a pretend door --------------------------------------------------------------------------------
class DoorCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Door)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.door = f"http://127.0.0.1:{cls.server.server_address[1]}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        from test_adapters import PretendStorage

        from onedoorai.adapters.evidence_store.gcs import CloudStorage

        Door.calls, Door.judge_says, Door.broken = [], "GRADE: C", False
        self.gcs = PretendStorage()
        self.store = CloudStorage("your-evidence-bucket", http=self.gcs, token=lambda: "pretend-token")
        self.out = Path(tempfile.mkdtemp())

    def gate(self, folder, *extra, read_fn=None, run_id="r1"):
        from onedoorai.gate.cli import main

        return main(["--settings", str(folder), "--door", self.door, "--run-id", run_id, "--summaries", str(self.out), *extra],
                    store=self.store, keys=dict(KEYS), read_fn=read_fn)

    def stored(self, name):
        return self.gcs.objects[f"evidence/gemini-3.8-flash/r1/{name}"]


@unittest.skipIf(inspect_ai is None or yaml is None, "inspect_ai is not installed (pip install onedoorai[inspect])")
class GateRunTest(DoorCase):

    def test_a_pass_stores_evidence_and_a_summary_with_key_names_never_values(self):
        self.assertEqual(self.gate(settings_folder()), 0)
        ev = json.loads(self.stored("evidence.json"))
        self.assertEqual((ev["verdict"], ev["alias"], ev["model"], ev["judge"]["alias"]), ("pass", "evals-next", "gemini-3.8-flash", "evals-judge"))
        self.assertEqual(ev["keys"], {"candidate": "evals_candidate", "judge": "evals_judge"})
        self.assertEqual([c["scorer"] for c in ev["runs"][0]["checks"]], ["model_graded_qa", "includes"])
        self.assertGreater(ev["cost_usd"]["candidate"], 0)  # the catalogue's price, given to Inspect
        summary = json.loads(self.stored("summary/evidence/gemini-3.8-flash.json"))
        self.assertEqual(summary, json.loads((self.out / "evidence" / "gemini-3.8-flash.json").read_text()))
        self.assertEqual(summary["verdict"], "pass")
        import hashlib
        self.assertEqual(summary["evidence_sha256"], hashlib.sha256(self.stored("evidence.json")).hexdigest())
        log_name = ev["runs"][0]["log"].rsplit("/", 1)[1]
        self.assertEqual(ev["runs"][0]["log_sha256"], hashlib.sha256(self.stored(log_name)).hexdigest())
        for name, data in self.gcs.objects.items():  # no key value anywhere in the evidence, the logs included
            for v in KEYS.values():
                self.assertNotIn(v.encode(), data, name)
        # the candidate was called with the candidate key, the judge with the judge key, every call tagged
        self.assertEqual({(m, k) for m, k, _ in Door.calls}, {("evals-next", KEYS["candidate"]), ("evals-judge", KEYS["judge"])})
        self.assertNotIn(None, {t for _, _, t in Door.calls})

    def test_below_a_threshold_exits_1_with_a_failing_summary(self):
        Door.judge_says = "GRADE: I"
        self.assertEqual(self.gate(settings_folder()), 1)
        self.assertEqual(json.loads(self.stored("summary/evidence/gemini-3.8-flash.json"))["verdict"], "fail")

    def test_a_run_that_did_not_finish_exits_2_with_no_summary(self):
        Door.broken = True
        self.assertEqual(self.gate(settings_folder()), 2)
        self.assertFalse([n for n in self.gcs.objects if "/summary/" in n])
        self.assertFalse((self.out / "evidence").exists())

    def test_tagging_off_exits_2(self):
        from inspect_ai.log import read_eval_log

        def untagged(location):
            log = read_eval_log(location)
            for e in log.samples[0].events:
                if e.event == "model" and e.call:
                    e.call.request.get("extra_headers", {}).pop("X-Task-Id", None)
            return log

        self.assertEqual(self.gate(settings_folder(), read_fn=untagged), 2)
        self.assertFalse([n for n in self.gcs.objects if "/summary/" in n])

    def test_evidence_that_cannot_be_stored_exits_2(self):
        folder = settings_folder()
        self.assertEqual(self.gate(folder), 0)
        self.assertEqual(self.gate(folder), 2)  # the same run id: the store refuses to overwrite

    def test_the_judge_is_never_graded_at_run_time(self):
        calls = len(Door.calls)
        self.assertEqual(self.gate(settings_folder(judge_model="gemini-3.8-flash")), 2)
        self.assertEqual(len(Door.calls), calls)  # refused before any call

    def test_no_key_no_run(self):
        from onedoorai.gate.cli import main

        self.assertEqual(main(["--settings", str(settings_folder()), "--door", self.door, "--run-id", "r1"],
                              store=self.store, keys={"candidate": KEYS["candidate"]}), 2)


# ---- the two steps, against the settings rules -----------------------------------------------------------------------
@unittest.skipIf(inspect_ai is None or yaml is None or not TERRAFORM, "needs inspect_ai, pyyaml and terraform")
class TwoStepApprovalTest(DoorCase):
    def plan(self, folder):
        tf = ROOT / "core" / "settings"
        subprocess.run([TERRAFORM, f"-chdir={tf}", "init", "-backend=false", "-input=false"], check=True, capture_output=True)
        r = subprocess.run([TERRAFORM, f"-chdir={tf}", "plan", "-input=false", "-no-color", f"-var=dir={Path(folder).as_posix()}"],
                           capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def approve(self, folder):
        cat = (folder / "catalogue.yaml").read_text().replace("status: candidate", "status: approved")
        (folder / "catalogue.yaml").write_text(cat)

    def test_candidate_then_gate_then_approved_only_with_a_passing_summary(self):
        folder = settings_folder()
        code, out = self.plan(folder)
        self.assertEqual(code, 0, out)  # step 1: the candidate merges; only eval keys can call it (stage 1 rules)
        # the gate runs on the merged candidate (as the workflow would), and the bot PR commits its summary
        self.assertEqual(self.gate(folder, "--aliases", "candidates"), 0)
        (folder / "evidence").mkdir()
        shutil.copy(self.out / "evidence" / "gemini-3.8-flash.json", folder / "evidence" / "gemini-3.8-flash.json")
        code, out = self.plan(folder)
        self.assertEqual(code, 0, out)  # a summary in the settings changes nothing by itself
        self.approve(folder)
        code, out = self.plan(folder)
        self.assertEqual(code, 0, out)  # step 2: approved, with its evidence
        (folder / "evidence" / "gemini-3.8-flash.json").unlink()
        code, out = self.plan(folder)
        self.assertNotEqual(code, 0)  # approved without a summary: refused
        self.assertIn("is approved without passing evidence", out)
        shutil.copy(self.out / "evidence" / "gemini-3.8-flash.json", folder / "evidence" / "gemini-3.8-flash.json")
        cat = (folder / "catalogue.yaml").read_text().replace("includes: 1.0", "includes: 0.99")
        (folder / "catalogue.yaml").write_text(cat)
        code, out = self.plan(folder)
        self.assertIn("is approved without passing evidence", out)  # the suite changed: the summary is stale

    def test_a_failing_summary_never_approves(self):
        folder = settings_folder()
        Door.judge_says = "GRADE: I"
        self.assertEqual(self.gate(folder), 1)
        self.approve(folder)
        (folder / "evidence").mkdir()
        shutil.copy(self.out / "evidence" / "gemini-3.8-flash.json", folder / "evidence" / "gemini-3.8-flash.json")
        code, out = self.plan(folder)
        self.assertNotEqual(code, 0)
        self.assertIn("is approved without passing evidence", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
