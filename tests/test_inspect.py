"""The Inspect plug-in (onedoorai[inspect]) against a pretend door that records each call's X-Task-Id.

Needs the package installed with the extra (the entry point must be in the environment):
  pip install ".[inspect]" openai && python -m unittest tests.test_inspect
Skipped when inspect_ai is not installed.
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# last, not first: with the plug-in installed, Inspect names its hook after the installed package (onedoorai/...)
sys.path.append(str(Path(__file__).resolve().parents[1] / "src"))

try:
    import inspect_ai  # noqa: F401
    from inspect_ai import Task, eval as inspect_eval, task
    from inspect_ai.dataset import Sample
    from inspect_ai.log import read_eval_log
    from inspect_ai.model import get_model
    from inspect_ai.scorer import Score, Target, accuracy, model_graded_qa, scorer
    from inspect_ai.solver import TaskState, generate, solver
    from inspect_ai.util import subtask
except ImportError:
    inspect_ai = None

from onedoorai.inspect.ids import EVAL_ID_MAX, HEADER, KEY, MAX, correlation_id  # noqa: E402

SEEN = []  # (model, key, task id)


class Door(BaseHTTPRequestHandler):
    def do_GET(self):  # /key/info, /team/info, /model/info: closed on the apps' door
        self.answer(404, {"error": "not found"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        model = body.get("model", "")
        SEEN.append((model, self.headers.get("Authorization", "")[7:], self.headers.get(HEADER)))
        text = "GRADE: C" if model.startswith("judge") else "Paris"
        usage = {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}
        if not body.get("stream"):
            return self.answer(200, {"id": "c1", "object": "chat.completion", "created": 1, "model": model, "usage": usage,
                                     "choices": [{"index": 0, "finish_reason": "stop",
                                                  "message": {"role": "assistant", "content": text}}]})
        chunk = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": model}
        events = [{**chunk, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]},
                  {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                  {**chunk, "choices": [], "usage": usage}]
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


def door_model(name, key):
    return get_model(f"litellm-proxy/{name}", api_key=key, model_info=False)


if inspect_ai is not None:
    @scorer(metrics=[accuracy()])
    def own_judge():
        """A scorer that calls a model of its own, with its own key."""
        async def score(state: TaskState, target: Target):
            out = await door_model("judge-own", "sk-judge2").generate("Is this right? " + state.output.completion)
            return Score(value=1 if "GRADE: C" in out.completion else 0)
        return score

    @subtask
    async def side_question(text: str):
        return (await get_model().generate(text)).completion

    @solver
    def with_subtask():
        async def solve(state, generate_):
            await side_question("A side question")
            return state
        return solve

    @task
    def capitals(sub: bool = False):
        return Task(dataset=[Sample(input=f"Capital of France? ({i})", target="Paris", id=f"q{i}") for i in range(3)],
                    solver=[with_subtask(), generate()] if sub else [generate()],
                    scorer=[model_graded_qa(model_role="grader"), own_judge()])


@unittest.skipIf(inspect_ai is None, "inspect_ai is not installed (pip install onedoorai[inspect])")
class PluginTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Door)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        os.environ["LITELLM_PROXY_BASE_URL"] = f"http://127.0.0.1:{cls.server.server_address[1]}/v1"
        os.environ["INSPECT_REQUIRED_HOOKS"] = "onedoorai/onedoorai_correlation"  # a run without the plug-in fails
        cls.logs = tempfile.mkdtemp()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        os.environ.pop("INSPECT_REQUIRED_HOOKS", None)

    def run_eval(self, **task_args):
        SEEN.clear()
        log = inspect_eval(capitals(**task_args), model=door_model("cand", "sk-cand"), epochs=2, log_dir=self.logs,
                           model_roles={"grader": door_model("judge", "sk-judge")}, display="none", max_samples=6)[0]
        self.assertEqual(log.status, "success", log.error)
        return read_eval_log(log.location)

    def check(self, log, calls_per_sample):
        ids = {}
        for s in log.samples:
            cid = correlation_id(log.eval.eval_id, s.uuid)
            self.assertEqual(s.store.get(KEY), cid)  # kept in the log, so the dashboard can join without re-making it
            ids[cid] = s
        self.assertEqual(len(ids), 6)  # 3 samples x 2 epochs: one id each
        tagged = {}
        for model, key, cid in SEEN:
            self.assertIn(cid, ids, (model, cid))  # every call carries a logged sample's id: none untagged
            tagged.setdefault(cid, []).append((model, key))
        for cid, calls in tagged.items():
            self.assertEqual(sorted(calls), sorted(calls_per_sample), cid)
        self.assertEqual(set(tagged), set(ids))

    def test_every_call_of_a_sample_carries_its_id_judges_included(self):
        log = self.run_eval()
        self.check(log, [("cand", "sk-cand"), ("judge", "sk-judge"), ("judge-own", "sk-judge2")])

    def test_a_subtask_keeps_the_id(self):
        log = self.run_eval(sub=True)
        self.check(log, [("cand", "sk-cand"), ("cand", "sk-cand"), ("judge", "sk-judge"), ("judge-own", "sk-judge2")])

    def test_off_switch(self):
        os.environ["ONEDOORAI_INSPECT_TAG"] = "off"
        os.environ.pop("INSPECT_REQUIRED_HOOKS", None)
        try:
            self.run_eval()
        finally:
            os.environ.pop("ONEDOORAI_INSPECT_TAG")
            os.environ["INSPECT_REQUIRED_HOOKS"] = "onedoorai/onedoorai_correlation"
        self.assertEqual({cid for _, _, cid in SEEN}, {None})


class IdTest(unittest.TestCase):
    def test_the_id_fits_the_doors_rule(self):
        import re
        rule = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
        self.assertEqual(correlation_id("k4NFaWEtsGBEtyasNGz2wc", "U3Mkzsyu3QbKkyWCRcfhxr"),
                         "k4NFaWEtsGBEtyasNGz2wc.U3Mkzsyu3QbKkyWCRcfhxr")
        long = correlation_id("e" * 40, "u" * 22)
        self.assertEqual(long, "e" * EVAL_ID_MAX + "." + "u" * 22)  # the eval id is cut; the sample's uuid stays whole
        for cid in (long, correlation_id("a b/c", "xéy"), correlation_id(None, "u" * 80)):
            self.assertRegex(cid, rule)
            self.assertLessEqual(len(cid), MAX)


@unittest.skipIf(inspect_ai is None, "inspect_ai is not installed")
class FactsTest(unittest.TestCase):
    def test_prices_from_the_catalogue(self):
        from inspect_ai.model import get_model_info

        from onedoorai.inspect import facts

        catalogue = {"models": {"gemini-3.5-flash": {"price": {"input": 0.3, "output": 2.5}, "context_length": 1048576},
                                "no-price": {"locations": ["eu"]}}}
        team = {"models": {"fast": {"model": "gemini-3.5-flash"}, "other": {"model": "no-price"}}}
        done = facts.register(catalogue, "evals", team)
        self.assertEqual(list(done), ["litellm-proxy/evals-fast"])  # nothing guessed for a model with no price
        info = get_model_info("litellm-proxy/evals-fast")
        self.assertEqual((info.cost.input, info.cost.output, info.context_length), (0.3, 2.5, 1048576))

    def test_a_derived_vllm_price_is_one_blended_price(self):
        from inspect_ai.model import get_model_info

        from onedoorai.inspect import facts

        catalogue = {"models": {"qwen3-vllm": {"provider": "vllm", "price": {
            "gpu_hour_usd": 0.35, "tokens_per_hour": 700000, "estimated_on": "2026-12-03", "basis": "a load test"}}}}
        team = {"models": {"own": {"model": "qwen3-vllm"}}}
        self.assertEqual(list(facts.register(catalogue, "evals", team)), ["litellm-proxy/evals-own"])
        info = get_model_info("litellm-proxy/evals-own")
        self.assertAlmostEqual(info.cost.input, 0.5)   # USD per million tokens: 0.35 / 700,000 x 1,000,000
        self.assertAlmostEqual(info.cost.output, 0.5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
