"""onedoorai gate: the plan from the settings, the run through a pretend door, the evidence store, the summaries, the bot
pull request, and the evaluation lifecycle end to end against the settings rules (Terraform): candidate, approval,
stale, re-test, rejected, past the deadline.

The run tests need the package installed with its extra (Inspect names the plug-in's hook after the installed package):
  pip install "dist/onedoorai-*.whl[inspect]" openai pyyaml && python -m unittest tests.test_gate
The lifecycle tests also need terraform on the PATH (or TERRAFORM). Each part is skipped without what it needs.
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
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

from onedoorai import evidence  # noqa: E402
from onedoorai.gate import plan as gplan  # noqa: E402
from onedoorai.gate import pr as gpr  # noqa: E402

TERRAFORM = os.environ.get("TERRAFORM") or shutil.which("terraform")
DATA = ROOT / "core" / "settings" / "testdata" / "evals"
KEYS = {"candidate": "sk-pretend-candidate-0001", "retest": "sk-pretend-retest-0003", "judge": "sk-pretend-judge-0002"}


# ---- a pretend door -------------------------------------------------------------------------------------------------
class Door(BaseHTTPRequestHandler):
    calls = []                 # (model, key, X-Task-Id)
    judge_says = "GRADE: C"
    broken = False
    allowed = None             # {key: {model names}}: as LiteLLM's key model lists; None lets every key call every model

    unavailable = False        # the door's guardrail cannot be asked: 503 guardrail_unavailable (1.1.4)
    version_in_body = False
    readiness_blocked = False

    def do_GET(self):
        if self.path == "/v1/models":  # the door's filter names the version here too, also on a refusal without a key
            return self.answer(401, {"error": "no key"}, {"X-LiteLLM-Version": "1.110.3"})
        if self.path == "/health/readiness":  # as the door's filter answers: LiteLLM 1.110.3's body, the version header
            if Door.readiness_blocked:  # the Google edition's load balancer serves only the inference paths
                return self.answer(404, {"error": "fault filter abort"})
            if Door.version_in_body:  # a LiteLLM that names it in the public answer
                return self.answer(200, {"status": "healthy", "db": "connected", "litellm_version": "1.110.4"})
            return self.answer(200, {"status": "healthy", "db": "connected"}, {"X-LiteLLM-Version": "1.110.3"})
        self.answer(404, {"error": "not found"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        model = body.get("model", "")
        key = self.headers.get("Authorization", "")[7:]
        Door.calls.append((model, key, self.headers.get("X-Task-Id")))
        if Door.allowed is not None and model not in Door.allowed.get(key, set()):
            return self.answer(401, {"error": {"message": f"key not allowed to access model {model}"}})
        if Door.unavailable and model != "evals-judge":
            return self.answer(503, {"error": {"message": "Content blocked by Model Armor (modelarmor: guardrail_unavailable)",
                                               "type": "guardrail_unavailable", "param": None, "code": "503"}})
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

    def answer(self, code, value, headers=None):
        data = json.dumps(value).encode()
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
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


def settings_folder(status="candidate", judge_model="gemini-3.1-flash-lite", changed=None, licence=None):
    """Governed evaluation settings with a task file of their own: a model, its eval alias, the judge, the eval keys."""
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
{f'    licence: {licence}' + chr(10) if licence else ''}  gemini-3.1-flash-lite: {{locations: [eu], review_by: "2099-01-01"}}
residency:
  eu: {{locations: [eu]}}
limits: {{max_monthly_usd: 100, max_key_days: 90}}
evals:
  team: evals
  judge: judge
{f'  changed: "{changed}"' + chr(10) if changed else ''}  suites:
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
  retest: {{models: "*approved", budget_usd: 5}}
  judge: {{models: [judge], budget_usd: 10}}
""")
    return d


def set_line(folder, old, new):
    cat = (folder / "catalogue.yaml").read_text().replace(old, new)
    (folder / "catalogue.yaml").write_text(cat)


# ---- the plan -------------------------------------------------------------------------------------------------------
@unittest.skipIf(yaml is None, "pyyaml is not installed")
class PlanTest(unittest.TestCase):
    def setUp(self):
        self.s = gplan.Settings.read(DATA)

    def test_candidates_run_through_the_eval_alias_with_the_candidate_key(self):
        [subject] = gplan.subjects(self.s, ["candidates"])
        self.assertEqual((subject.name, subject.model, subject.door_alias, subject.role),
                         ("gemini-3.8-flash", "gemini-3.8-flash", "evals-next", "candidate"))
        self.assertEqual([e["task"] for e in subject.entries], ["inspect_evals/arc_easy", "suites/faq.py"])
        self.assertEqual((subject.summary_dir, subject.trigger, subject.evaluation_type, subject.previous_summary),
                         ("evidence/gemini-3.8-flash", "new_model", "qualification", None))
        self.assertEqual(self.s.judge(), ("evals-judge", "gemini-3.1-flash-lite"))

    def test_an_approved_model_is_tested_again_with_the_retest_key_only(self):
        [s] = gplan.subjects(self.s, ["gemini-3.5-flash"])
        self.assertEqual((s.door_alias, s.role, s.evaluation_type, s.trigger), ("evals-fast", "retest", "retest", "manual_revalidation"))
        self.assertEqual(s.previous_summary["path"], "evidence/gemini-3.5-flash/20261201T100000Z.json")
        self.assertNotIn("fast", self.s.eval_key_models("candidate"))  # the candidate key never calls an approved model
        self.assertEqual(self.s.eval_key_models("retest"), ["fast"])   # nor the retest key a candidate, nor the judge

    def test_from_a_diff_only_what_changed(self):
        same = gplan.Settings.read(DATA)
        self.assertEqual([x.name for x in gplan.subjects(self.s, None, same)], ["gemini-3.8-flash"])
        same.catalogue["evals"]["suites"]["platform-baseline"][0]["thresholds"]["choice"] = 0.7  # the threshold went up
        found = gplan.subjects(self.s, None, same)
        self.assertEqual([x.name for x in found], ["gemini-3.8-flash", "gemini-3.5-flash"])
        self.assertEqual([x.reasons for x in found], [[], []])
        before = gplan.Settings.read(DATA)
        before.teams["support"]["models"]["chat"]["model"] = "gemini-2.5-flash"  # the team moved its alias
        self.assertIn("support/chat", [x.name for x in gplan.subjects(self.s, None, before)])

    def test_stale_models_are_picked_up_with_what_changed(self):
        s = gplan.Settings.read(DATA.parent / "evals-newjudge")
        self.assertEqual((s.model_state("gemini-3.5-flash"), s.team_state("support", "chat")), ("stale", "stale"))
        found = {x.name: x for x in gplan.subjects(s, None, s)}  # nothing changed in this diff: picked up as stale
        self.assertEqual(sorted(found), ["gemini-3.5-flash", "gemini-3.8-flash", "support/chat"])
        for n in ("gemini-3.5-flash", "support/chat"):
            self.assertEqual((found[n].role, found[n].evaluation_type, found[n].trigger), ("retest", "retest", "judge_changed"))
        self.assertEqual([x.name for x in gplan.subjects(s, ["stale"])], ["gemini-3.5-flash", "support/chat"])

    def test_a_diff_run_never_repeats_a_verdict_for_the_same_configuration(self):
        s = gplan.Settings.read(DATA.parent / "evals-rejected")
        self.assertEqual(s.model_state("gemini-3.5-flash"), "rejected")
        self.assertNotIn("gemini-3.5-flash", [x.name for x in gplan.subjects(s, None, s)])  # e.g. after its evidence merged
        self.assertIn("gemini-3.5-flash", [x.name for x in gplan.subjects(s, ["stale"])])  # by name, it is re-tested

    def test_past_its_deadline_a_subject_is_named_withdrawn(self):
        # 1.1.4 (live test, 1 December 2026: the diff run past a deadline recorded a generic run error)
        s = gplan.Settings.read(DATA.parent / "evals-pastdeadline")
        self.assertEqual(s.deadline("gemini-3.5-flash").strftime("%Y-%m-%d"), "2000-01-15")  # evals.changed + 14 days
        found = {x.name: x for x in gplan.subjects(s, ["stale"])}
        for n in ("gemini-3.5-flash", "support/chat"):
            self.assertEqual(len(found[n].reasons), 1, found[n].reasons)
            self.assertTrue(found[n].reasons[0].startswith("withdrawn: deadline 2000-01-15 passed"), found[n].reasons)
        # before the deadline: no reason, it is re-tested
        late = datetime.datetime(2000, 1, 10, tzinfo=datetime.timezone.utc)
        self.assertIsNone(s.withdrawn("gemini-3.5-flash", now=late))
        # a rejected model: its grace period from the failed verdict's timestamp (2099-01-01 + 14 days), not yet past
        r = gplan.Settings.read(DATA.parent / "evals-rejected")
        self.assertEqual(r.deadline("gemini-3.5-flash").strftime("%Y-%m-%d"), "2099-01-15")
        self.assertEqual([x.reasons for x in gplan.subjects(r, ["gemini-3.5-flash"])], [[]])
        # approved: no deadline
        self.assertIsNone(self.s.deadline("gemini-3.5-flash"))

    def test_a_subject_with_no_eval_alias_is_reported_with_its_reason(self):
        self.s.teams["evals"]["models"].pop("fast")
        [s] = gplan.subjects(self.s, ["support/chat"])
        self.assertIn("no eval team model on 'gemini-3.5-flash' that the retest key may call", s.reasons[0])

    def test_a_team_suite_on_the_replacement_and_a_trigger_given(self):
        [s] = gplan.subjects(self.s, ["support/chat:gemini-3.8-flash#new_model"])
        self.assertEqual((s.model, s.door_alias, s.role, s.trigger, s.summary_dir),
                         ("gemini-3.8-flash", "evals-next", "candidate", "new_model", "evidence/teams/support/chat"))
        with self.assertRaises(gplan.PlanError):
            gplan.subjects(self.s, ["gemini-3.5-flash#because"])

    def test_a_part_of_the_suites_approves_nothing(self):
        [s] = gplan.subjects(self.s, ["gemini-3.5-flash"], tasks=["suites/faq.py"])
        self.assertEqual(([e["task"] for e in s.entries], s.summary_dir), (["suites/faq.py"], ""))
        self.assertEqual(gplan.subjects(self.s, ["gemini-3.5-flash"], tasks=["onedoorai/scorecard"]), [])

    def test_the_list_mode_needs_no_keys_and_no_door(self):
        from onedoorai.gate.cli import main

        self.assertEqual(main(["--settings", str(DATA), "--list"]), 0)

    def test_settings_without_governed_evaluation_have_nothing_to_gate(self):
        from onedoorai.gate.cli import main

        example = ROOT / "settings" / "example"
        self.assertEqual(gplan.subjects(gplan.Settings.read(example), ["candidates"]), [])
        self.assertEqual(gplan.subjects(gplan.Settings.read(example), ["all"]), [])
        self.assertEqual(main(["--settings", str(example)]), 0)  # nothing to test: no keys, no door needed
        with self.assertRaises(gplan.PlanError):
            gplan.subjects(gplan.Settings.read(example), ["gemini-3.5-flash"])


# ---- the bot pull request -------------------------------------------------------------------------------------------
def a_summary(status="passed"):
    return evidence.summary(subject="gemini-3.8-flash", evaluation_type="qualification", trigger="new_model", run_id="r1",
                            status=status, failure_category="quality_threshold" if status == "failed" else None,
                            why=None if status in evidence.VERDICTS else "the door did not answer",
                            model="gemini-3.8-flash", provider_model="vertex/gemini-3.8-flash",
                            judge={"alias": "evals-judge", "model": "gemini-3.1-flash-lite"}, digest="sha256:" + "a" * 64,
                            previous_summary=None, evidence="gs://your-evidence-bucket/evidence/gemini-3.8-flash/r1/evidence.json",
                            evidence_sha256="0", logs=[], when="2026-12-15T10:00:00+00:00", gateway_version="1.1.3")


class PullRequestTest(unittest.TestCase):
    REL = "evidence/gemini-3.8-flash/20261215T100000Z.json"

    def source(self, value):
        src = Path(tempfile.mkdtemp())
        f = src / "gemini-3.8-flash" / "r1" / "summary" / self.REL
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps(value))
        return src

    def test_the_summaries_are_added_on_a_branch_and_a_pr_is_opened_with_the_workflow_token(self):
        src, repo = self.source(a_summary()), Path(tempfile.mkdtemp())
        ran = []
        done = gpr.open_pr(src, settings="settings", run_id="r1", repo=repo, run=lambda c: ran.append(c) or "")
        self.assertEqual(ran[0], ["git", "checkout", "-b", "evals/r1"])
        self.assertIn(["git", "add", f"settings/{self.REL}"], ran)
        self.assertEqual(ran[-2], ["git", "push", "origin", "evals/r1"])
        self.assertEqual(ran[-1][:3], ["gh", "pr", "create"])
        self.assertIn("**passed**", ran[-1][-1])
        self.assertIn(["write", f"settings/{self.REL}"], done)
        written = json.loads((repo / "settings" / self.REL).read_text())
        self.assertEqual(written, a_summary())  # copied as the gate wrote it: nothing invented
        commit = [c for c in ran if "commit" in c][0]
        self.assertIn("user.name=github-actions[bot]", commit)

    def test_every_outcome_is_committed_and_a_summary_is_never_written_over(self):
        src, repo = self.source(a_summary("error")), Path(tempfile.mkdtemp())
        ran = []
        gpr.open_pr(src, settings="settings", run_id="r1", repo=repo, run=lambda c: ran.append(c) or "")
        self.assertIn("**error**", ran[-1][-1])
        with self.assertRaisesRegex(ValueError, "only ever added"):
            gpr.open_pr(src, settings="settings", run_id="r2", repo=repo, run=lambda c: "")

    def test_anything_that_is_not_a_summary_is_refused(self):
        with self.assertRaises(ValueError):
            gpr.collect(self.source({**a_summary(), "status": "maybe"}))
        src = self.source(a_summary())
        g = src / "y" / "summary" / "evidence" / "gemini-3.8-flash.json"  # the old single-file path
        g.parent.mkdir(parents=True)
        g.write_text(json.dumps(a_summary()))
        with self.assertRaisesRegex(ValueError, "<UTC timestamp>"):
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

        Door.calls, Door.judge_says, Door.broken, Door.allowed, Door.unavailable = [], "GRADE: C", False, None, False
        self.gcs = PretendStorage()
        self.store = CloudStorage("your-evidence-bucket", http=self.gcs, token=lambda: "pretend-token")
        self.out = Path(tempfile.mkdtemp())

    def gate(self, folder, *extra, read_fn=None, run_id="r1", keys=None):
        from onedoorai.gate.cli import main

        # a summary is named by its UTC second: two runs in the same second would write the same file, and the second
        # would replace the first (CI, 2026-12-21: a passed summary lost, so a failed re-test read as never passed)
        while int(time.time()) == getattr(self, "_last_gate_second", None):
            time.sleep(0.05)
        code = main(["--settings", str(folder), "--door", self.door, "--run-id", run_id, "--summaries", str(self.out), *extra],
                    store=self.store, keys=dict(keys or KEYS), read_fn=read_fn)
        self._last_gate_second = int(time.time())  # the summary is named at the run's start or end: the next run waits past both
        return code

    def stored(self, name, subject="gemini-3.8-flash", run_id="r1"):
        return self.gcs.objects[f"evidence/{subject}/{run_id}/{name}"]

    def summary(self, subject="gemini-3.8-flash", run_id="r1"):
        [name] = [n for n in self.gcs.objects if n.startswith(f"evidence/{subject}/{run_id}/summary/")]
        return name, json.loads(self.gcs.objects[name])

    def local_summary(self, folder_rel="evidence/gemini-3.8-flash"):
        [f] = list((self.out / folder_rel).glob("*.json"))
        return f


@unittest.skipIf(inspect_ai is None or yaml is None, "inspect_ai is not installed (pip install onedoorai[inspect])")
class GateRunTest(DoorCase):

    def test_a_run_whose_evidence_is_refused_writes_no_summary_file(self):
        # live test, 1.1.5: a second run with the same run id was refused by the store (exit 2), yet --summaries wrote
        # a "passed" summary naming evidence the store does not hold; it goes to the job's log line only
        Door.allowed = {KEYS["candidate"]: {"evals-next"}, KEYS["judge"]: {"evals-judge"}}
        self.assertEqual(self.gate(settings_folder()), 0)
        shutil.rmtree(self.out / "evidence")
        self.assertEqual(self.gate(settings_folder()), 2)
        self.assertEqual(list(self.out.rglob("*.json")), [])

    def test_the_evidence_names_the_models_licence_when_the_catalogue_has_one(self):
        Door.allowed = {KEYS["candidate"]: {"evals-next"}, KEYS["judge"]: {"evals-judge"}}
        self.assertEqual(self.gate(settings_folder(licence="Apache-2.0")), 0)
        ev = json.loads(self.stored("evidence.json"))
        self.assertEqual(ev["licence"], "Apache-2.0")
        self.assertNotIn("cost_note", ev)

    def test_a_pass_stores_evidence_and_a_summary_with_its_provenance_and_key_names_never_values(self):
        Door.allowed = {KEYS["candidate"]: {"evals-next"}, KEYS["judge"]: {"evals-judge"}}  # LiteLLM's key model lists
        self.assertEqual(self.gate(settings_folder()), 0)
        ev = json.loads(self.stored("evidence.json"))
        self.assertNotIn("licence", ev)
        self.assertEqual((ev["status"], ev["alias"], ev["model"], ev["judge"]["alias"]), ("passed", "evals-next", "gemini-3.8-flash", "evals-judge"))
        self.assertEqual(ev["keys"], {"model": "evals_candidate", "judge": "evals_judge"})
        self.assertEqual((ev["evaluation_type"], ev["trigger"], ev["run_id"], ev["previous_summary"]), ("qualification", "new_model", "r1", None))
        self.assertEqual([c["scorer"] for c in ev["runs"][0]["checks"]], ["model_graded_qa", "includes"])
        self.assertGreater(ev["cost_usd"]["candidate"], 0)  # the catalogue's price, given to Inspect
        self.assertIsNone(ev["cost_usd"]["judge"])  # the judge's model has no price: unknown, never a made-up 0
        self.assertEqual(ev["tokens"]["candidate"], {"input": 3000, "output": 300})
        name, summary = self.summary()
        self.assertTrue(name.endswith(".json") and "/summary/evidence/gemini-3.8-flash/" in name)
        self.assertEqual(summary, json.loads(self.local_summary().read_text()))
        self.assertEqual((summary["status"], summary["failure_category"], summary["provider_model"]), ("passed", None, "vertex/gemini-3.8-flash"))
        import hashlib
        self.assertEqual(summary["evidence_sha256"], hashlib.sha256(self.stored("evidence.json")).hexdigest())
        log_name = ev["runs"][0]["log"].rsplit("/", 1)[1]
        self.assertEqual(ev["runs"][0]["log_sha256"], hashlib.sha256(self.stored(log_name)).hexdigest())
        for n, data in self.gcs.objects.items():  # no key value anywhere in the evidence, the logs included
            for v in KEYS.values():
                self.assertNotIn(v.encode(), data, n)
        self.assertEqual({(m, k) for m, k, _ in Door.calls}, {("evals-next", KEYS["candidate"]), ("evals-judge", KEYS["judge"])})
        self.assertNotIn(None, {t for _, _, t in Door.calls})
        # the provenance is in the .eval log too: Inspect's own metadata and tags
        from inspect_ai.log import read_eval_log

        local = Path(tempfile.mkdtemp()) / log_name
        local.write_bytes(self.stored(log_name))
        log = read_eval_log(str(local), header_only=True)
        self.assertEqual(log.eval.metadata["onedoorai"]["trigger"], "new_model")
        self.assertEqual(log.eval.metadata["onedoorai"]["run_id"], "r1")
        self.assertIn("qualification", log.eval.tags)

    def test_below_a_threshold_is_failed_quality_threshold_exit_1(self):
        Door.judge_says = "GRADE: I"
        self.assertEqual(self.gate(settings_folder()), 1)
        _, s = self.summary()
        self.assertEqual((s["status"], s["failure_category"]), ("failed", "quality_threshold"))

    def test_a_run_that_did_not_finish_is_an_error_never_a_quality_failure_and_is_recorded(self):
        Door.broken = True
        self.assertEqual(self.gate(settings_folder()), 2)
        _, s = self.summary()
        self.assertEqual((s["status"], s["failure_category"]), ("error", None))
        self.assertIn("did not finish", s["why"])
        import hashlib  # durable, and linked to its evidence by digest
        self.assertEqual(s["evidence_sha256"], hashlib.sha256(self.stored("evidence.json")).hexdigest())

    def test_an_unavailable_guardrail_is_an_error_at_once_never_retried(self):
        # 1.1.4 (live test, 1 December 2026: a door answering 500 for Model Armor kept the gate retrying for minutes)
        import time

        Door.unavailable = True
        started = time.monotonic()
        self.assertEqual(self.gate(settings_folder()), 2)
        self.assertLess(time.monotonic() - started, 60)
        _, s = self.summary()
        self.assertEqual((s["status"], s["failure_category"]), ("error", None))
        self.assertIn("guardrail was unavailable (503 guardrail_unavailable)", s["why"])
        # per sample: the call and the HTTP client's own two quick retries at most, never Inspect's retries until timeout
        self.assertLessEqual(len([c for c in Door.calls if c[0] == "evals-next"]), 9)

    def test_the_evidence_names_the_litellm_version_the_door_runs(self):
        self.assertEqual(self.gate(settings_folder()), 0)
        self.assertEqual(json.loads(self.stored("evidence.json"))["litellm_version"], "1.110.3")
        from onedoorai.gate.cli import door_litellm_version

        self.assertEqual(door_litellm_version(self.door), "1.110.3")
        self.assertIsNone(door_litellm_version("http://127.0.0.1:9/v1", timeout=2))  # nothing answers: null, no failure
        Door.version_in_body = True
        try:
            self.assertEqual(door_litellm_version(self.door), "1.110.4")
        finally:
            Door.version_in_body = False
        Door.readiness_blocked = True  # live test 1.1.4: the load balancer refuses readiness; the model list names it
        try:
            self.assertEqual(door_litellm_version(self.door), "1.110.3")
        finally:
            Door.readiness_blocked = False
        self.assertIsNone(door_litellm_version(None))

    def test_tagging_off_is_an_error(self):
        from inspect_ai.log import read_eval_log

        def untagged(location):
            log = read_eval_log(location)
            for e in log.samples[0].events:
                if e.event == "model" and e.call:
                    e.call.request.get("extra_headers", {}).pop("X-Task-Id", None)
            return log

        self.assertEqual(self.gate(settings_folder(), read_fn=untagged), 2)
        self.assertEqual(self.summary()[1]["status"], "error")

    def test_an_incomplete_run_is_incomplete(self):
        from inspect_ai.log import read_eval_log

        def short(location):
            log = read_eval_log(location)
            log.results.total_samples = log.results.completed_samples + 1
            return log

        self.assertEqual(self.gate(settings_folder(), read_fn=short), 2)
        self.assertEqual(self.summary()[1]["status"], "incomplete")

    def test_evidence_that_cannot_be_stored_exits_2_and_the_log_line_keeps_the_summary(self):
        folder = settings_folder()
        self.assertEqual(self.gate(folder), 0)
        lines = []
        from onedoorai.gate.plan import Settings, subjects
        from onedoorai.gate.run import Gate

        s = Settings.read(folder)
        gate = Gate(s, door=self.door, keys=dict(KEYS), store=self.store, run_id="r1", say=lambda x, **k: lines.append(json.loads(x)))
        results, code = gate.run(subjects(s, ["candidates"]))
        self.assertEqual(code, 2)  # the same run id: the store refuses to overwrite
        self.assertFalse(lines[0]["evidence_stored"])
        self.assertEqual(lines[0]["summary"]["status"], "passed")

    def test_the_judge_is_never_graded_at_run_time(self):
        calls = len(Door.calls)
        self.assertEqual(self.gate(settings_folder(judge_model="gemini-3.8-flash")), 2)
        self.assertEqual(len(Door.calls), calls)  # refused before any call
        self.assertEqual(self.summary()[1]["status"], "error")

    def test_no_key_no_run(self):
        self.assertEqual(self.gate(settings_folder(), keys={"candidate": KEYS["candidate"]}), 2)
        self.assertIn("no judge key", self.summary()[1]["why"])

    def test_a_key_secret_manager_cannot_read_is_an_error_with_its_evidence(self):
        from unittest import mock

        from onedoorai.gate import cli, keys as k

        def read(project, roles):
            if roles == ["judge"]:
                raise RuntimeError("the judge eval key could not be read (secret llm-eval-key-judge: HTTP 400)")
            return {r: KEYS[r] for r in roles}

        with mock.patch.object(k, "from_secret_manager", side_effect=read):
            code = cli.main(["--settings", str(settings_folder()), "--door", self.door, "--run-id", "r1", "--keys", "secret-manager"],
                            store=self.store, read_fn=None)
        self.assertEqual(code, 2)
        summary = self.summary()[1]
        self.assertEqual(summary["status"], "error")  # recorded, with its evidence: never a run with no record
        self.assertIn("no judge key", summary["why"])
        self.assertIn("HTTP 400", summary["why"])
        self.assertIn("evidence.json", " ".join(self.gcs.objects))


# ---- the lifecycle, against the settings rules ----------------------------------------------------------------------
@unittest.skipIf(inspect_ai is None or yaml is None or not TERRAFORM, "needs inspect_ai, pyyaml and terraform")
class LifecycleTest(DoorCase):
    def plan(self, folder, base=None):
        tf = ROOT / "core" / "settings"
        subprocess.run([TERRAFORM, f"-chdir={tf}", "init", "-backend=false", "-input=false"], check=True, capture_output=True)
        cmd = [TERRAFORM, f"-chdir={tf}", "plan", "-input=false", "-no-color", f"-var=dir={Path(folder).as_posix()}"]
        if base:
            cmd.append(f"-var=base_dir={Path(base).as_posix()}")
        r = subprocess.run(cmd, capture_output=True, text=True)
        return r.returncode, " ".join((r.stdout + r.stderr).split())  # Terraform wraps its messages

    def commit_summary(self, folder):
        """What the bot PR does: add the run's summary to the settings."""
        f = self.local_summary()
        target = folder / "evidence" / "gemini-3.8-flash" / f.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(f, target)
        f.unlink()

    def test_candidate_then_gate_then_approved_only_with_a_passing_summary(self):
        folder = settings_folder()
        Door.allowed = {KEYS["candidate"]: {"evals-next"}, KEYS["judge"]: {"evals-judge"}}
        code, out = self.plan(folder)
        self.assertEqual(code, 0, out)  # step 1: the candidate merges; only eval keys can call it
        self.assertEqual(self.gate(folder, "--aliases", "candidates"), 0)
        self.commit_summary(folder)
        code, out = self.plan(folder)
        self.assertEqual(code, 0, out)  # a summary in the settings changes nothing by itself
        set_line(folder, "status: candidate", "status: approved")
        code, out = self.plan(folder)
        self.assertEqual(code, 0, out)  # step 2: approved, with its evidence
        self.assertNotIn("stale_models", out)
        # once approved, the candidate key may no longer call it (its key model list): only the retest key can
        Door.allowed = {KEYS["candidate"]: set(), KEYS["retest"]: {"evals-next"}, KEYS["judge"]: {"evals-judge"}}
        self.assertEqual(self.gate(folder, "--aliases", "gemini-3.8-flash", run_id="r2", keys={"candidate": KEYS["candidate"], "judge": KEYS["judge"]}), 2)
        first = len(Door.calls)
        self.assertEqual(self.gate(folder, "--aliases", "gemini-3.8-flash", run_id="r3"), 0)
        self.assertEqual({k for _, k, _ in Door.calls[first:]} - {KEYS["judge"]}, {KEYS["retest"]})

    def test_failed_error_and_incomplete_never_approve(self):
        for status, setup in (("failed", lambda: setattr(Door, "judge_says", "GRADE: I")), ("error", lambda: setattr(Door, "broken", True))):
            Door.judge_says, Door.broken = "GRADE: C", False
            folder = settings_folder()
            setup()
            self.gate(folder, run_id=status)
            self.assertEqual(json.loads(self.local_summary().read_text())["status"], status)
            self.commit_summary(folder)
            set_line(folder, "status: candidate", "status: approved")
            code, out = self.plan(folder)
            self.assertNotEqual(code, 0, status)
            self.assertIn("is approved without passing evidence", out)

    def test_a_changed_configuration_makes_the_pass_stale_and_a_retest_restores_or_rejects(self):
        folder = settings_folder()
        self.assertEqual(self.gate(folder), 0)
        self.commit_summary(folder)
        set_line(folder, "status: candidate", "status: approved")
        self.assertEqual(self.plan(folder)[0], 0)
        base = Path(tempfile.mkdtemp()) / "base"  # the pull request's base (plan.yml passes it as base_dir)
        shutil.copytree(folder, base)
        set_line(folder, "includes: 1.0", "includes: 0.99")  # the suite changed: the pass is for another configuration
        code, out = self.plan(folder)
        self.assertNotEqual(code, 0)  # stale needs a deadline written in the settings
        self.assertIn("has no deadline: set evals.changed", out)
        code, out = self.plan(folder, base)  # founder, 2026-11-30: the pull request itself must set the date
        self.assertNotEqual(code, 0)
        self.assertIn("catalogue: model 'gemini-3.8-flash': this change alters its suites, so its evidence is stale: set evals.changed to today's date", out)
        set_line(folder, "  judge: judge\n", '  judge: judge\n  changed: "2099-01-01"\n')
        self.assertEqual(self.plan(folder, base)[0], 0)
        code, out = self.plan(folder)
        self.assertEqual(code, 0, out)  # stale, still served, and every plan says so
        self.assertIn("gemini-3.8-flash (stale): serving until 2099-01-15", out)
        s = gplan.Settings.read(folder)
        [subject] = gplan.subjects(s, None, s)  # picked up as stale with what changed
        self.assertEqual((subject.trigger, subject.role, subject.evaluation_type), ("suite_changed", "retest", "retest"))
        self.assertEqual(self.gate(folder, "--aliases", "stale", run_id="r2"), 0)
        self.commit_summary(folder)
        code, out = self.plan(folder)
        self.assertEqual(code, 0, out)
        self.assertNotIn("stale_models", out)  # approved again
        # a failed re-test: rejected, with its own grace period from the failed summary's timestamp (founder, 2026-11-30),
        # not from evals.changed; every plan says so loudly, naming the model, the teams on it and the date
        Door.judge_says = "GRADE: I"
        self.assertEqual(self.gate(folder, "--aliases", "gemini-3.8-flash", run_id="r3"), 1)
        failed_at = datetime.datetime.strptime(self.local_summary().name, "%Y%m%dT%H%M%SZ.json")
        self.commit_summary(folder)
        until = (failed_at + datetime.timedelta(days=14)).strftime("%Y-%m-%d")
        code, out = self.plan(folder)
        self.assertEqual(code, 0, out)
        self.assertIn(f"REJECTED gemini-3.8-flash: its re-test failed on {failed_at:%Y-%m-%d}; teams on it: evals/next; "
                      f"serving until {until}, then no longer served", out)
        set_line(folder, "    status: approved\n", '    status: approved\n    stale_until: "2099-02-01"\n')
        self.assertIn("serving until 2099-02-01, then no longer served", self.plan(folder)[1])  # stale_until, as it is later
        set_line(folder, 'stale_until: "2099-02-01"', 'stale_until: "2000-01-01"')
        code, out = self.plan(folder)
        self.assertEqual(code, 0, out)  # an earlier stale_until never shortens the grace period
        self.assertIn(f"serving until {until}, then no longer served", out)

    def test_a_second_change_on_the_same_day_keeps_todays_date(self):
        folder = settings_folder()
        self.assertEqual(self.gate(folder), 0)
        self.commit_summary(folder)
        set_line(folder, "status: candidate", "status: approved")
        today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        set_line(folder, "  judge: judge\n", f'  judge: judge\n  changed: "{today}"\n')  # an earlier change today set it
        base = Path(tempfile.mkdtemp()) / "base"
        shutil.copytree(folder, base)
        set_line(folder, "includes: 1.0", "includes: 0.99")  # a second change today: the date is already today's
        code, out = self.plan(folder, base)
        self.assertEqual(code, 0, out)
        set_line(base, f'changed: "{today}"', 'changed: "2000-01-01"')  # an old date left as it was: still refused
        set_line(folder, f'changed: "{today}"', 'changed: "2000-01-01"')
        code, out = self.plan(folder, base)
        self.assertNotEqual(code, 0)
        self.assertIn("set evals.changed to today's date", out)

    def test_a_new_judge_makes_the_previous_pass_not_count(self):
        folder = settings_folder()
        self.assertEqual(self.gate(folder), 0)
        self.commit_summary(folder)
        set_line(folder, "status: candidate", "status: approved")
        self.assertEqual(self.plan(folder)[0], 0)
        set_line(folder, "  gemini-3.1-flash-lite:", '  gemini-3.2-flash-lite: {locations: [eu], review_by: "2099-01-01"}\n  gemini-3.1-flash-lite:')
        evals = (folder / "teams" / "evals.yaml").read_text().replace("judge: {model: gemini-3.1-flash-lite", "judge: {model: gemini-3.2-flash-lite")
        (folder / "teams" / "evals.yaml").write_text(evals)
        code, out = self.plan(folder)
        self.assertIn("has no deadline", out)
        self.assertEqual(gplan.subjects(gplan.Settings.read(folder), ["stale"])[0].trigger, "judge_changed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
