"""A call the provider refuses (429) leaves one usage record, whole or streamed: GATEWAY=http://... python test_failed_calls.py

Needs fake_upstream.py on port 9200 and the gateway's container (GATEWAY_CONTAINER, default "gateway") to read its log,
or GATEWAY_LOG: the log file of a gateway run without Docker.
"""
import json
import os
import subprocess
import time
import unittest
import urllib.error
import urllib.request
import uuid

GATEWAY = os.environ["GATEWAY"]
CONTAINER = os.environ.get("GATEWAY_CONTAINER", "gateway")
WAIT = float(os.environ.get("RECORD_WAIT_SECONDS", "10"))  # more than the usage record's own wait (3 s)


def call(model, stream, task, text="hello"):
    body = {"model": model, "stream": stream, "messages": [{"role": "user", "content": text}]}
    r = urllib.request.Request(GATEWAY + "/v1/chat/completions", json.dumps(body).encode(),
                               {"Authorization": "Bearer sk-test", "Content-Type": "application/json", "X-Task-Id": task})
    try:
        with urllib.request.urlopen(r, timeout=60) as a:
            return a.status, a.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def records(task):
    if os.environ.get("GATEWAY_LOG"):  # a gateway run outside Docker, writing to this file
        with open(os.environ["GATEWAY_LOG"], encoding="utf-8", errors="replace") as f:
            text = f.read()
    else:
        log = subprocess.run(["docker", "logs", CONTAINER], capture_output=True, text=True, timeout=60)
        text = log.stdout + log.stderr
    out = []
    for line in text.splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if isinstance(x, dict) and x.get("message") == "llm usage" and (x.get("llm_usage") or {}).get("task") == task:
            out.append(x["llm_usage"])
    return out


class FailedCallsTest(unittest.TestCase):
    def test_a_429_leaves_one_record_whole_or_streamed(self):
        run = uuid.uuid4().hex[:8]
        cases = {f"{run}-{model}-{'stream' if stream else 'whole'}": (model, stream)
                 for model in ("pretend-limited-gemini", "pretend-limited-openai") for stream in (False, True)}
        for task, (model, stream) in cases.items():
            status, body = call(model, stream, task)
            with self.subTest(task):
                self.assertEqual(status, 429, body[:200])
        time.sleep(WAIT)
        for task in cases:
            with self.subTest(task):
                got = records(task)
                self.assertEqual(len(got), 1, got)
                self.assertEqual((got[0]["ok"], got[0]["name"], got[0]["key"] is None or isinstance(got[0]["key"], str)),
                                 (False, cases[task][0], True))
                self.assertEqual(got[0]["error_code"], "429", got[0])

    def test_a_streamed_failure_record_matches_a_whole_one(self):
        """LiteLLM 1.110.3 hands a streamed upstream failure only to async_post_call_failure_hook, without its logging
        object and with the provider's own exception (VertexAIError); the record fills the rest in. Remove the fill-in
        when LiteLLM reports streamed failures like whole ones."""
        run = uuid.uuid4().hex[:8]
        for model in ("pretend-limited-gemini", "pretend-limited-openai"):
            whole, streamed = f"{run}-{model}-w", f"{run}-{model}-s"
            self.assertEqual(call(model, False, whole)[0], 429)
            self.assertEqual(call(model, True, streamed)[0], 429)
            time.sleep(WAIT)
            (w,), (s,) = records(whole), records(streamed)
            with self.subTest(model):
                for k in ("ok", "name", "model", "error", "error_code", "input_tokens", "output_tokens", "cost_usd"):
                    self.assertEqual(s[k], w[k], (k, s, w))
                self.assertEqual(s["error"], "RateLimitError")
                self.assertTrue(s["model"], s)
                self.assertEqual((s["input_tokens"], s["output_tokens"], s["cost_usd"]), (0, 0, 0.0))
                self.assertIsInstance(s["seconds"], float)

    def test_a_refused_streamed_answer_leaves_one_record(self):
        """The model answered, the guardrail held the streamed answer and refused it: one record, as for a whole answer.
        Works around LiteLLM 1.110.3, whose Model Armor streaming hook yields the refusal as a terminal error item, so no
        logging hook runs (FullArmor writes the record). Remove when LiteLLM logs such a call itself."""
        run = uuid.uuid4().hex[:8]
        cases = {"pretend-bad": ["pi_and_jailbreak"], "pretend-skip": ["a filter was not run"]}
        for model, named in cases.items():
            for stream in (False, True):
                task = f"{run}-{model}-{'s' if stream else 'w'}"
                status, body = call(model, stream, task)
                with self.subTest(task):
                    self.assertEqual(status, 400, body[:200])
                    self.assertIn("blocked", body)
        time.sleep(WAIT)
        for model, named in cases.items():
            whole, streamed = records(f"{run}-{model}-w"), records(f"{run}-{model}-s")
            with self.subTest(model):
                self.assertEqual((len(whole), len(streamed)), (1, 1), (whole, streamed))
                s, w = streamed[0], whole[0]
                self.assertEqual((s["ok"], s["error"], s["error_code"], s["filters"]), (False, "HTTPException", "400", named))
                self.assertEqual((s["name"], s["model"], s["filters"]), (w["name"], w["model"], w["filters"]))
                self.assertGreater(s["output_tokens"], 0)  # the model was called: its tokens are charged
                self.assertTrue(s["usage_known"], s)  # 1.1.4: and the record says the counts are known
                self.assertNotIn("BLOCKWORD", json.dumps(s))  # never the answer's words
                self.assertNotIn("SKIPWORD", json.dumps(s))

    def test_a_refused_streamed_thinking_answer_has_the_providers_counts(self):
        """1.1.4 (live test: a thinking model's refused stream was counted 13 output tokens against 263 whole): the door
        asks for the provider's usage, so the record carries the same counts as the whole answer's, thinking included,
        and the caller, who did not ask, never sees the usage chunk."""
        run = uuid.uuid4().hex[:8]
        out = {}
        for stream in (False, True):
            task = f"{run}-gemini-{'s' if stream else 'w'}"
            out[stream] = call("pretend-gemini", stream, task, "say the bad word")
            with self.subTest(task):
                self.assertEqual(out[stream][0], 400, out[stream][1][:200])
        time.sleep(WAIT)
        (w,), (s,) = records(f"{run}-gemini-w"), records(f"{run}-gemini-s")
        self.assertEqual(s["usage_from"], "provider", s)
        self.assertNotIn("usage_estimate", s)
        self.assertEqual((s["input_tokens"], s["output_tokens"]), (w["input_tokens"], w["output_tokens"]), (s, w))
        self.assertGreater(s["output_tokens"], 200)  # the thinking tokens are counted
        self.assertEqual(s["cost_usd"], w["cost_usd"])
        self.assertNotIn('"usage"', out[True][1])

    def test_a_clean_stream_shows_usage_only_to_a_caller_who_asked(self):
        def chunks(options):
            body = {"model": "pretend-gemini", "stream": True, "messages": [{"role": "user", "content": "hello"}]}
            if options is not None:
                body["stream_options"] = options
            r = urllib.request.Request(GATEWAY + "/v1/chat/completions", json.dumps(body).encode(),
                                       {"Authorization": "Bearer sk-test", "Content-Type": "application/json"})
            with urllib.request.urlopen(r, timeout=60) as a:
                text = a.read().decode()
            self.assertIn("data: [DONE]", text)
            return [json.loads(x[5:]) for x in text.splitlines() if x.startswith("data: {")]

        plain = chunks(None)
        self.assertTrue(plain)
        self.assertEqual([c for c in plain if "usage" in c], [])
        self.assertIn("a plain answer", "".join((ch.get("delta") or {}).get("content") or "" for c in plain for ch in c["choices"]))
        asked = [c["usage"] for c in chunks({"include_usage": True}) if c.get("usage")]
        self.assertEqual(asked[-1]["completion_tokens"], 263, asked)

    def test_a_refusal_is_not_recorded_twice(self):
        task = "refused-" + uuid.uuid4().hex[:8]
        for stream in (False, True):
            status, body = call("pretend", stream, task, "BLOCKWORD")
            self.assertEqual(status, 400, body[:200])
        time.sleep(WAIT)
        self.assertEqual(len(records(task)), 2)  # one each, as in 1.1.1; the new failure path adds none


if __name__ == "__main__":
    unittest.main(verbosity=2)
